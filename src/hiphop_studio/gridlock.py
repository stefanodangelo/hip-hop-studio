"""Grid lock: make bar 1 start at 0 and the song exactly N bars long.

The model rarely lands on the requested BPM or starts on a downbeat. This finds the real tempo
and first bar line from the audio, trims to that bar line, stretches to the requested tempo, and
trims or pads to the exact length, so that events drawn on a bar land on that bar.

It cannot fix a tempo that wanders inside the song; it reports the drift instead."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

HOP = 512
N_FFT = 2048
SEARCH = 0.08  # look for the real tempo within 8% of the requested one
MIN_CONFIDENCE = 0.15
DRIFT_WARN_S = 0.03


@dataclass
class GridInfo:
    target_bpm: float
    est_bpm: float = 0.0
    offset_s: float = 0.0  # where the first bar line is in the source
    stretch: float = 1.0  # tempo factor applied (target / estimated)
    confidence: float = 0.0
    drift_ms: float = 0.0
    locked: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        for k in ("est_bpm", "offset_s", "stretch", "confidence", "drift_ms"):
            d[k] = round(float(d[k]), 4)
        return d


def _flux(mono: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, float]:
    """Onset strength over time: whole band, and below 200 Hz (kicks and 808s)."""
    f, _, z = signal.stft(mono, sr, nperseg=N_FFT, noverlap=N_FFT - HOP, boundary=None)
    mag = np.log1p(30.0 * np.abs(z))
    diff = np.maximum(np.diff(mag, axis=1, prepend=mag[:, :1]), 0.0)
    full = diff.sum(axis=0)
    low = diff[f < 200].sum(axis=0)
    rate = sr / HOP
    return full, low, rate


def _prep(env: np.ndarray, rate: float) -> np.ndarray:
    k = max(3, int(rate * 0.4))
    local = np.convolve(env, np.ones(k) / k, mode="same")
    out = np.maximum(env - local, 0.0)
    return out / (out.max() + 1e-12)


def _score(
    env: np.ndarray, rate: float, bpm: float, offsets: np.ndarray, t_max: float
) -> np.ndarray:
    period = 60.0 / bpm
    n = int((t_max - offsets.max()) / period)
    beats = np.arange(max(n, 1)) * period
    pos = (offsets[:, None] + beats[None, :]) * rate
    return np.interp(pos, np.arange(len(env)), env, left=0.0, right=0.0).sum(axis=1)


def estimate_grid(mono: np.ndarray, sr: int, target_bpm: float) -> GridInfo:
    info = GridInfo(target_bpm=target_bpm)
    if len(mono) < sr * 4 or not np.any(mono):
        info.notes.append("too short or silent to find a tempo")
        return info
    full, low, rate = _flux(mono.astype("float64"), sr)
    env, env_low = _prep(full, rate), _prep(low, rate)
    t_max = len(env) / rate

    def best(bpms: np.ndarray, step_s: float) -> tuple[float, float, float, float]:
        top = (-1.0, 0.0, 0.0, 0.0)
        for bpm in bpms:
            offsets = np.arange(0.0, 60.0 / bpm, step_s)
            s = _score(env, rate, bpm, offsets, t_max)
            i = int(s.argmax())
            if s[i] > top[0]:
                med = float(np.median(s)) + 1e-9
                top = (float(s[i]), float(bpm), float(offsets[i]), float(s[i]) / med)
        return top

    _, bpm, offset, _ = best(
        np.arange(target_bpm * (1 - SEARCH), target_bpm * (1 + SEARCH) + 1e-9, 0.1), 0.006
    )
    _, bpm, offset, ratio = best(np.arange(bpm - 0.15, bpm + 0.15 + 1e-9, 0.01), 0.002)

    period = 60.0 / bpm
    phase_scores = []
    for p in range(4):
        pos = (offset + (p + 4 * np.arange(int((t_max - offset) / (4 * period)))) * period) * rate
        phase_scores.append(np.interp(pos, np.arange(len(env_low)), env_low).sum())
    phase = int(np.argmax(phase_scores))
    info.est_bpm = bpm
    # frames are timed by their start; an onset shows up about half a window later
    info.offset_s = offset + phase * period + N_FFT / 2 / sr
    info.confidence = float(min(1.0, max(0.0, (ratio - 1.0) / 2.0)))
    info.locked = info.confidence >= MIN_CONFIDENCE

    half = t_max / 2
    offs = np.arange(0.0, period, 0.002)
    first = _score(env[: int(half * rate)], rate, bpm, offs, half)
    second_env = env[int(half * rate) :]
    second = _score(second_env, rate, bpm, offs, len(second_env) / rate)
    shift = half % period  # where the second half's beats start relative to the first grid
    o1, o2 = offs[int(first.argmax())], (offs[int(second.argmax())] + shift) % period
    d = (o2 - o1 + period / 2) % period - period / 2
    info.drift_ms = abs(d) * 1000
    if info.drift_ms > DRIFT_WARN_S * 1000:
        info.notes.append(
            f"the tempo drifts about {info.drift_ms:.0f} ms between the halves of the song; "
            "events may sit slightly off the beat in one half"
        )
    return info


def _stretch(x: np.ndarray, sr: int, factor: float, notes: list[str]) -> np.ndarray:
    """Change tempo by `factor` (above 1 is faster) keeping pitch, with ffmpeg if present."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "in.wav", Path(tmp) / "out.wav"
            sf.write(str(a), x, sr, subtype="FLOAT")
            r = subprocess.run(  # noqa: S603
                [ffmpeg, "-y", "-loglevel", "error", "-i", str(a), "-filter:a",
                 f"atempo={factor:.6f}", "-c:a", "pcm_f32le", str(b)],
                capture_output=True, text=True, check=False,
            )  # fmt: skip
            if r.returncode == 0:
                y, _ = sf.read(str(b), dtype="float32", always_2d=True)
                return y
            notes.append(f"ffmpeg tempo change failed ({r.stderr.strip()[:120]}); used resampling")
    else:
        notes.append("ffmpeg not found: tempo matched by resampling, so pitch moves slightly")
    n = len(x)
    out_n = int(round(n / factor))
    return signal.resample(x, out_n, axis=0).astype("float32")


def conform(
    audio: np.ndarray, sr: int, info: GridInfo, bars: int, fade_ms: float = 10.0
) -> np.ndarray:
    """Cut at the first bar line, match the tempo, and make the result exactly `bars` bars."""
    total = int(round(bars * 4 * 60.0 / info.target_bpm * sr))
    x = audio
    if info.locked:
        start = int(round(info.offset_s * sr))
        x = x[start:] if start < len(x) else x
        factor = info.target_bpm / info.est_bpm
        if abs(factor - 1.0) > 0.0015:
            x = _stretch(x, sr, factor, info.notes)
            info.stretch = factor
    else:
        info.notes.append("no steady tempo found: only the length was fixed, events may be off")
    if len(x) >= total:
        out = x[:total].copy()
        n = int(sr * fade_ms / 1000)
        if len(x) > total and n:
            out[-n:] *= np.linspace(1.0, 0.0, n, dtype="float32")[:, None]
    else:
        info.notes.append(
            f"the audio is {(total - len(x)) / sr:.1f} s shorter than {bars} bars; padded with silence"
        )
        out = np.concatenate([x, np.zeros((total - len(x), x.shape[1]), dtype="float32")])
    return out
