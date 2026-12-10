"""Sample mode (R5): a loop is the harmony and the tempo, and the AI builds the beat around it.

The pipeline, in order: load a loop, detect its tempo and key, cut N bars, optionally clean it,
pitch it, stretch it to the song's grid, flip it per section, tile it over the arrangement. The
result is the Sample lane, exactly on the bar grid. ACE-Step's `complete` task then adds the
Drums + 808 around it.

Everything here is DSP in numpy and scipy, with no model: tempo from the onset envelope, key from
a chromagram, time-stretch and pitch-shift from a phase vocoder. It is good enough for loops of a
few bars. It is not studio-grade warping, and the stretch is kept within a few percent."""

from __future__ import annotations

import logging
import random
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from .brief import SampleSpec
from .keycheck import NOTES, chromagram, estimate_from_chroma
from .stems import split_drums_music

log = logging.getLogger(__name__)

WORK_SR = 44100
HOP = 256
MIN_BPM, MAX_BPM = 60.0, 200.0
FACTOR = {"normal": 1.0, "half": 0.5, "double": 2.0}
WARN_STRETCH = 0.05  # beyond this the stretch is audible: warn
MAX_STRETCH = 0.12  # beyond this refuse: pick half or double time instead
FADE_MS = 3.0
CHOP_XFADE_MS = 4.0
NO_DRUMS_NOTE = "drums removed with a harmonic/percussive filter, so some hits can remain"


class SampleError(ValueError):
    """Something the person can fix: shown to them as is."""


# ---- reading and analysis -----------------------------------------------------------------------


def to_stereo(audio: np.ndarray) -> np.ndarray:
    a = audio.astype("float32")
    if a.ndim == 1:
        a = a[:, None]
    if a.shape[1] == 1:
        a = np.repeat(a, 2, axis=1)
    return a[:, :2]


def resample(audio: np.ndarray, sr: int, to: int = WORK_SR) -> np.ndarray:
    if sr == to:
        return audio
    g = np.gcd(sr, to)
    return signal.resample_poly(audio, to // g, sr // g, axis=0).astype("float32")


def read_sample(path: Path) -> np.ndarray:
    """The file as stereo float32 at the working rate."""
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:  # noqa: BLE001 - libsndfile raises several types
        raise SampleError(f"could not read {path.name}: {exc}") from None
    return resample(to_stereo(data), sr)


def onset_envelope(mono: np.ndarray, sr: int = WORK_SR) -> tuple[np.ndarray, float]:
    """Positive spectral flux per frame, and the frame rate."""
    _, _, z = signal.stft(mono, sr, nperseg=1024, noverlap=1024 - HOP, boundary=None)
    mag = np.log1p(10.0 * np.abs(z))
    flux = np.maximum(np.diff(mag, axis=1), 0).sum(axis=0)
    flux = np.concatenate([[0.0], flux])
    return flux - flux.mean(), sr / HOP


def estimate_tempo(env: np.ndarray, fps: float) -> tuple[float, float]:
    """(bpm, confidence 0 to 1) from the autocorrelation of the onset envelope."""
    if len(env) < fps * 2 or not np.any(env):
        return 0.0, 0.0
    ac = signal.correlate(env, env, mode="full")[len(env) - 1 :]
    ac = ac / (ac[0] + 1e-12)
    lo, hi = int(fps * 60.0 / MAX_BPM), int(fps * 60.0 / MIN_BPM)
    hi = min(hi, len(ac) - 2)
    lags = np.arange(lo, hi)
    bpm = 60.0 * fps / lags
    # a mild preference for the range hip-hop lives in, so 70 is not read as 140 or 35
    prior = np.exp(-0.5 * (np.log2(bpm / 95.0) / 0.9) ** 2)
    score = ac[lo:hi] * prior
    best = int(np.argmax(score))
    lag = float(lags[best])
    if 0 < best < len(lags) - 1:  # parabolic peak for sub-frame precision
        y0, y1, y2 = ac[lo + best - 1], ac[lo + best], ac[lo + best + 1]
        denom = y0 - 2 * y1 + y2
        if abs(denom) > 1e-12:
            lag += 0.5 * (y0 - y2) / denom
    peak = float(ac[lo + best])
    floor = float(np.median(ac[lo:hi]))
    return 60.0 * fps / lag, float(np.clip((peak - floor) / (1 - floor + 1e-9) * 1.5, 0.0, 1.0))


def beat_phase(env: np.ndarray, fps: float, bpm: float) -> float:
    """Seconds into the file where the first strong beat falls, for beats `60/bpm` apart."""
    period = fps * 60.0 / bpm
    best, phase = -1.0, 0.0
    for p in np.arange(0, period, 0.5):
        idx = np.round(np.arange(p, len(env) - 1, period)).astype(int)
        total = float(env[idx].sum())
        if total > best:
            best, phase = total, float(p)
    return phase / fps


def downbeat_offset(env: np.ndarray, fps: float, bpm: float, phase_s: float) -> float:
    """The beat of four with the most onset energy is called the downbeat. Seconds into the file."""
    period = fps * 60.0 / bpm
    sums = np.zeros(4)
    for k, t in enumerate(np.arange(phase_s * fps, len(env) - 1, period)):
        sums[k % 4] += env[int(round(t))]
    first = int(np.argmax(sums))
    return phase_s + first * 60.0 / bpm


def key_of(audio: np.ndarray) -> tuple[str, float]:
    est = estimate_from_chroma(chromagram(audio.mean(axis=1), WORK_SR))
    return est.name, max(0.0, est.confidence)


def analyse(audio: np.ndarray, bpm_hint: float | None = None) -> dict[str, Any]:
    """Tempo, key and suggested loop points for a sample at the working rate.

    With `bpm_hint` (your correction of the tempo) the loop points are placed for that tempo."""
    mono = audio.mean(axis=1)
    env, fps = onset_envelope(mono)
    bpm, bpm_conf = estimate_tempo(env, fps)
    if bpm_hint:
        bpm = bpm_hint
    key, key_conf = key_of(audio)
    loops: dict[int, float] = {}
    if bpm > 0:
        phase = beat_phase(env, fps, bpm)
        down = downbeat_offset(env, fps, bpm, phase)
        bar_s = 240.0 / bpm
        dur = len(audio) / WORK_SR
        down = (down + 512 / WORK_SR) % bar_s  # the window centre is where the onset shows up
        if down > bar_s - 0.03 or down < 0.03:  # a hit at the very start, not a bar late
            down = 0.0
        for n in (1, 2, 4, 8):
            starts = [down + j * bar_s for j in range(64) if down + (j + n) * bar_s <= dur + 0.05]
            if not starts:
                continue
            # skip a silent lead-in: take the first start whose loop is not mostly quiet
            level = [
                _rms(audio[int(s * WORK_SR) : int((s + n * bar_s) * WORK_SR)]) for s in starts[:8]
            ]
            ok = [s for s, v in zip(starts, level, strict=False) if v >= 0.3 * max(level)]
            loops[n] = round(float(ok[0] if ok else starts[0]), 3)
    return {
        "duration_s": round(len(audio) / WORK_SR, 2),
        "bpm": round(float(bpm), 2),
        "bpm_confidence": round(float(bpm_conf), 2),
        "key": key,
        "key_confidence": round(float(key_conf), 2),
        "loops": {str(k): v for k, v in loops.items()},
    }


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x**2))) if len(x) else 0.0


# ---- time and pitch -----------------------------------------------------------------------------


def _stretch_mono(x: np.ndarray, rate: float, n_fft: int = 2048, hop: int = 512) -> np.ndarray:
    """Phase-vocoder time stretch. rate > 1 is faster and shorter."""
    _, _, z = signal.stft(x, nperseg=n_fft, noverlap=n_fft - hop, boundary="zeros", padded=True)
    frames = z.shape[1]
    steps = np.arange(0, frames - 1, rate)
    omega = 2 * np.pi * hop * np.arange(z.shape[0]) / n_fft
    acc = np.angle(z[:, 0])
    out = np.empty((z.shape[0], len(steps)), dtype=np.complex128)
    for i, t in enumerate(steps):
        k = int(t)
        frac = t - k
        mag = (1 - frac) * np.abs(z[:, k]) + frac * np.abs(z[:, k + 1])
        out[:, i] = mag * np.exp(1j * acc)
        dphi = np.angle(z[:, k + 1]) - np.angle(z[:, k]) - omega
        dphi -= 2 * np.pi * np.round(dphi / (2 * np.pi))
        acc = acc + omega + dphi
    _, y = signal.istft(out, nperseg=n_fft, noverlap=n_fft - hop, boundary=True)
    return y.astype("float32")


def time_stretch(audio: np.ndarray, rate: float) -> np.ndarray:
    if abs(rate - 1.0) < 1e-4:
        return audio
    return np.stack([_stretch_mono(audio[:, c], rate) for c in range(audio.shape[1])], axis=1)


def fit(audio: np.ndarray, n: int) -> np.ndarray:
    """Exactly `n` samples: stretch if the length is off by more than a hair, then trim or pad."""
    if len(audio) == 0:
        return np.zeros((n, audio.shape[1] if audio.ndim == 2 else 2), dtype="float32")
    if abs(len(audio) / n - 1.0) > 0.0005:
        audio = time_stretch(audio, len(audio) / n)
    if len(audio) >= n:
        return audio[:n].astype("float32")
    return np.pad(audio, ((0, n - len(audio)), (0, 0))).astype("float32")


def pitch_shift(audio: np.ndarray, semitones: int) -> np.ndarray:
    if semitones == 0:
        return audio
    factor = 2.0 ** (semitones / 12.0)
    stretched = time_stretch(audio, 1.0 / factor)  # longer when pitching up, same pitch
    n = len(audio)
    return signal.resample(stretched, n, axis=0).astype("float32")  # back to length, pitch moved


def shift_key(name: str, semitones: int) -> str:
    root, mode = name.split()
    return f"{NOTES[(NOTES.index(root) + semitones) % 12]} {mode}"


# ---- the plan ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    source_bpm: float
    song_bpm: int
    factor: float
    bars_per_loop: int  # song bars one loop lasts
    stretch: float  # >1 speeds the sample up
    key: str  # the song's key, after the pitch
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_bpm": round(self.source_bpm, 2),
            "song_bpm": self.song_bpm,
            "factor": self.factor,
            "bars_per_loop": self.bars_per_loop,
            "stretch_pct": round((self.stretch - 1) * 100, 1),
            "key": self.key,
            "warnings": list(self.warnings),
        }


def make_plan(spec: SampleSpec) -> Plan:
    """Song tempo, key and stretch from the sample's settings. Raises SampleError if it cannot work."""
    source = spec.bpm_source or spec.detected_bpm
    if not source:
        raise SampleError("the tempo of the sample is not known yet: pick the file again")
    factor = FACTOR[spec.time]
    cand = source * factor
    song_bpm = spec.bpm or int(round(cand))
    if not MIN_BPM <= song_bpm <= MAX_BPM:
        raise SampleError(
            f"that gives {song_bpm} BPM, outside {MIN_BPM:g} to {MAX_BPM:g}. Try Normal or another time"
        )
    off = song_bpm / cand
    warnings: list[str] = []
    if abs(off - 1) > MAX_STRETCH:
        raise SampleError(
            f"{song_bpm} BPM is {abs(off - 1) * 100:.0f}% away from the sample at {cand:.0f} BPM. "
            "Keep it within about 12%, or use half or double time"
        )
    ideal = spec.loop_bars * song_bpm / source
    bars = int(round(ideal))
    if ideal < 0.75 or bars < 1:
        raise SampleError(
            f"a {spec.loop_bars}-bar loop would last less than a bar at {song_bpm} BPM. "
            "Pick a longer loop or Normal time"
        )
    # the loop is played at the speed that makes its native length fit the bars it gets
    native_s = spec.loop_bars * 240.0 / source
    target_s = bars * 240.0 / song_bpm
    stretch = native_s / target_s
    if abs(stretch - 1) > MAX_STRETCH:
        raise SampleError(
            f"fitting {spec.loop_bars} bars to {bars} bars at {song_bpm} BPM needs a "
            f"{abs(stretch - 1) * 100:.0f}% stretch. Pick another loop length or time"
        )
    if abs(stretch - 1) > WARN_STRETCH:
        warnings.append(f"stretched {abs(stretch - 1) * 100:.0f}%, which can sound smeared")
    key = spec.key or spec.detected_key
    if not key:
        raise SampleError("the key of the sample is not known yet: pick the file again")
    if spec.clean == "no_drums":
        warnings.append(NO_DRUMS_NOTE)
    return Plan(
        source, song_bpm, factor, bars, stretch, shift_key(key, spec.pitch), tuple(warnings)
    )


def render_loop(audio: np.ndarray, spec: SampleSpec, plan: Plan) -> np.ndarray:
    """One loop, cleaned, pitched and stretched to exactly `bars_per_loop` bars at the song tempo."""
    start = int(round(spec.loop_start_s * WORK_SR))
    native = int(round(spec.loop_bars * 240.0 / plan.source_bpm * WORK_SR))
    if start >= len(audio):
        raise SampleError("the loop starts after the end of the file")
    seg = audio[start : start + native]
    if len(seg) < native * 0.9:
        raise SampleError(
            f"only {len(seg) / WORK_SR:.1f} s are left after the start point, "
            f"{native / WORK_SR:.1f} s are needed. Move the start earlier or pick fewer bars"
        )
    if len(seg) < native:
        seg = np.pad(seg, ((0, native - len(seg)), (0, 0)))
    if spec.clean == "no_drums":
        seg = split_drums_music(seg, WORK_SR).music
    seg = pitch_shift(seg, spec.pitch)
    n = int(round(plan.bars_per_loop * 240.0 / plan.song_bpm * WORK_SR))
    return fit(seg, n)


# ---- flips and arranging --------------------------------------------------------------------------


def _fades(x: np.ndarray, ms: float = FADE_MS, head: bool = True, tail: bool = True) -> np.ndarray:
    k = min(len(x) // 2, int(WORK_SR * ms / 1000))
    if k <= 0:
        return x
    x = x.copy()
    if head:
        x[:k] *= np.linspace(0.0, 1.0, k, endpoint=False, dtype="float32")[:, None]
    if tail:
        x[-k:] *= np.linspace(1.0, 0.0, k, endpoint=False, dtype="float32")[:, None]
    return x


def chop_slices(loop: np.ndarray, pieces: int) -> list[np.ndarray]:
    """Cut a loop at its onsets, near an even grid. The cuts land on the strongest hit within 40 ms."""
    n = len(loop)
    env, fps = onset_envelope(loop.mean(axis=1))
    cuts = [0]
    for i in range(1, pieces):
        target = i * n / pieces
        lo = int(max(cuts[-1] + WORK_SR * 0.1, target - 0.04 * WORK_SR))
        hi = int(min(n - WORK_SR * 0.1, target + 0.04 * WORK_SR))
        if hi <= lo:
            cuts.append(int(target))
            continue
        frames = np.arange(int(lo / HOP), int(hi / HOP) + 1)
        frames = frames[frames < len(env)]
        cuts.append(int(frames[np.argmax(env[frames])] * HOP) if len(frames) else int(target))
    cuts.append(n)
    return [loop[a:b] for a, b in zip(cuts[:-1], cuts[1:], strict=False) if b > a]


def _resequence(slices: list[np.ndarray], rng: random.Random) -> np.ndarray:
    order = list(range(len(slices)))
    for _ in range(8):  # a permutation that is not the identity
        rng.shuffle(order)
        if order != sorted(order):
            break
    parts = [_fades(slices[i], CHOP_XFADE_MS) for i in order]
    return np.concatenate(parts)


def arrange(
    loop: np.ndarray,
    plan: Plan,
    sections: list[tuple[str, int]],
    flip: str,
    seed: int,
    extra_bars: int = 0,
) -> np.ndarray:
    """The loop tiled over the sections, stereo at the working rate, `total + extra` bars long.

    Each section restarts the loop on its first bar. The last section continues for the extra
    bars, which is the spare bar grid lock trims. `chop` plays the original on the first pass of
    every section and a resequenced version on every other pass of verses and bridges."""
    bar = 240.0 / plan.song_bpm * WORK_SR
    total_bars = sum(b for _, b in sections) + extra_bars
    out = np.zeros((int(round(total_bars * bar)), 2), dtype="float32")
    base = loop[::-1].copy() if flip == "reverse" else loop
    slices = chop_slices(loop, plan.bars_per_loop * 2) if flip == "chop" else []
    start_bar = 0
    for si, (kind, bars) in enumerate(sections):
        end_bar = start_bar + bars + (extra_bars if si == len(sections) - 1 else 0)
        s, e = int(round(start_bar * bar)), int(round(end_bar * bar))
        pos, rep = s, 0
        while pos < e:
            piece = base
            if flip == "chop" and kind in ("verse", "bridge") and rep % 2 == 1 and len(slices) > 1:
                rng = random.Random(seed * 100003 + si * 101 + rep)
                piece = _resequence(slices, rng)
            end = min(e, pos + len(piece))
            chunk = piece[: end - pos]
            truncated = end - pos < len(piece)
            out[pos:end] = _fades(
                chunk, head=rep == 0 or flip == "chop", tail=truncated or end == e
            )
            pos += len(piece)
            rep += 1
        start_bar = end_bar
    return out


def effective_key(spec: SampleSpec) -> str | None:
    key = spec.key or spec.detected_key
    return shift_key(key, spec.pitch) if key else None


def brief_fields(spec: SampleSpec, plan: Plan) -> dict[str, Any]:
    root, mode = plan.key.split()
    return {
        "bpm": plan.song_bpm,
        "key_root": root,
        "key_colour": "soulful_major" if mode == "major" else "dark_minor",
    }


def bar_s(bpm: float) -> float:
    return 240.0 / bpm


def new_asset_name(prefix: str = "sample_gen_") -> str:
    return f"{prefix}{uuid.uuid4().hex[:6]}.flac"


# ---- generation state -----------------------------------------------------------------------------


class GenState:
    """What the "make a sample with AI" jobs of each song are doing, for the screen to poll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}

    def get(self, song_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._data.get(song_id, {"pending": 0, "error": None}))

    def update(self, song_id: str, **fields: Any) -> None:
        with self._lock:
            cur = self._data.setdefault(song_id, {"pending": 0, "error": None})
            cur.update(fields)

    def add(self, song_id: str, delta: int) -> None:
        with self._lock:
            cur = self._data.setdefault(song_id, {"pending": 0, "error": None})
            cur["pending"] = max(0, cur["pending"] + delta)
