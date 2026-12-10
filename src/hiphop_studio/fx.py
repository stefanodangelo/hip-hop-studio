"""Arrangement events applied to the lanes, in code, so they land exactly on their bar.

All positions come from one Timeline: bar and beat counts map to sample positions by the same
rounding everywhere, so a stop drawn on bar 9 starts on the sample where bar 9 starts."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

from .arrangement import BEATS_PER_BAR, Event, is_music_like
from .tempomap import TempoMap

RAMP_MS = 1.5  # click-free edges around mutes, kept inside the muted span's neighbourhood
LOW_HZ = 200.0  # what "808 only" and "keep 808" leave
OPEN_HZ = 18000.0
BLOCK = 256
ORDER = ["filter", "only_808", "drop_out", "beat_stop"]  # then the additive events


@dataclass(frozen=True)
class Timeline:
    total_samples: int
    bars: int
    sr: int
    tempo: TempoMap | None = None  # set when the song changes tempo (a beat switch)

    def beat(self, absolute_beat: int) -> int:
        """Sample position of an absolute, zero-based beat."""
        if self.tempo is not None and self.tempo.uniform_bpm is None:
            return self.tempo.sample(self.tempo.beat_s(absolute_beat), self.total_samples)
        return int(round(absolute_beat * self.total_samples / (self.bars * BEATS_PER_BAR)))

    def bar_start(self, bar: int) -> int:
        """Sample position where the 1-based bar starts."""
        return self.beat((bar - 1) * BEATS_PER_BAR)

    def span(self, event: Event) -> tuple[int, int]:
        a, b = event.span_beats()
        return self.beat(a), self.beat(b)


def _ramp_len(sr: int) -> int:
    return max(1, int(sr * RAMP_MS / 1000))


def mute(x: np.ndarray, s: int, e: int, sr: int) -> None:
    """Silence [s, e) exactly, with short fades just outside it to avoid clicks."""
    r = _ramp_len(sr)
    n = len(x)
    s, e = max(0, s), min(n, e)
    if e <= s:
        return
    a = max(0, s - r)
    if s > a:
        x[a:s] *= np.linspace(1.0, 0.0, s - a, endpoint=False, dtype="float32")[:, None]
    x[s:e] = 0.0
    b = min(n, e + r)
    if b > e:
        x[e:b] *= np.linspace(0.0, 1.0, b - e, endpoint=False, dtype="float32")[:, None]


def keep_lows(x: np.ndarray, s: int, e: int, sr: int, hz: float = LOW_HZ) -> None:
    """Replace [s, e) with only its low end (kick and 808 body)."""
    n = len(x)
    s, e = max(0, s), min(n, e)
    if e <= s:
        return
    pad = int(sr * 0.25)
    a, b = max(0, s - pad), min(n, e + pad)
    sos = signal.butter(4, hz, btype="low", fs=sr, output="sos")
    lows = signal.sosfiltfilt(sos, x[a:b], axis=0).astype("float32")
    r = _ramp_len(sr)
    out = lows[s - a : e - a].copy()
    k = min(r, len(out))
    fade = np.linspace(0.0, 1.0, k, endpoint=False, dtype="float32")[:, None]
    out[:k] = x[s : s + k] * (1 - fade) + out[:k] * fade
    out[-k:] = x[e - k : e] * fade[::-1] + out[-k:] * (1 - fade[::-1])
    x[s:e] = out


def sweep(x: np.ndarray, s: int, e: int, sr: int, closed_hz: float, opening: bool) -> None:
    """Low-pass whose cutoff moves between `closed_hz` and fully open across [s, e)."""
    n = len(x)
    s, e = max(0, s), min(n, e)
    if e - s < BLOCK:
        return
    lo, hi = np.log(closed_hz), np.log(OPEN_HZ)
    n_blocks = (e - s + BLOCK - 1) // BLOCK
    zi: list[np.ndarray | None] = [None] * x.shape[1]
    for i in range(n_blocks):
        frac = (i + 0.5) / n_blocks
        frac = frac if opening else 1.0 - frac
        fc = float(np.exp(lo + (hi - lo) * frac))
        sos = signal.butter(2, min(fc, sr * 0.45), btype="low", fs=sr, output="sos")
        a, b = s + i * BLOCK, min(e, s + (i + 1) * BLOCK)
        for ch in range(x.shape[1]):
            if zi[ch] is None:
                zi[ch] = signal.sosfilt_zi(sos) * x[a, ch]
            x[a:b, ch], zi[ch] = signal.sosfilt(sos, x[a:b, ch], zi=zi[ch])


def synth_riser(n: int, sr: int, kind: str, rng: np.random.Generator) -> np.ndarray:
    """A mono one-shot of `n` samples that builds up to its last sample."""
    t = np.arange(n) / sr
    noise = rng.standard_normal(n).astype("float32")
    if kind == "reverse_cymbal":
        env = np.exp(-(t[::-1]) * 3.0 / max(t[-1], 1e-6))  # a decaying crash, reversed
        sos = signal.butter(4, 3500.0, btype="high", fs=sr, output="sos")
        out = signal.sosfilt(sos, noise) * env
        out *= np.clip(t / max(t[-1], 1e-6), 0, 1) ** 0.6
    else:
        frac = t / max(t[-1], 1e-6)
        out = noise * frac**2.0
        buf = out[:, None].astype("float32")
        sweep(buf, 0, n, sr, 600.0, opening=True)
        tone = np.sin(2 * np.pi * np.cumsum(200.0 * 10.0**frac) / sr) * frac**2 * 0.35
        out = buf[:, 0] + tone
    out = out.astype("float32")
    fade = min(n, int(sr * 0.003))
    if fade:
        out[-fade:] *= np.linspace(1.0, 0.0, fade, dtype="float32")
    return out / (np.max(np.abs(out)) + 1e-9)


def apply_events(
    lanes: dict[str, np.ndarray],
    events: list[Event],
    tl: Timeline,
    assets: dict[str, np.ndarray] | None = None,
) -> dict[str, np.ndarray]:
    """Return processed copies of the lanes. Inputs are not modified."""
    out = {k: v.copy() for k, v in lanes.items()}
    sr = tl.sr
    harmonic = [k for k in out if is_music_like(k)]  # music, the sample and added instruments
    music_ref = max(max(float(np.max(np.abs(lanes[k]))) for k in harmonic), 0.05)
    ordered = sorted(
        (e for e in events if e.type in ORDER), key=lambda e: (ORDER.index(e.type), e.start_beat)
    )
    for e in ordered:
        s, t = tl.span(e)
        if e.type == "filter":
            for k in harmonic:
                sweep(out[k], s, t, sr, float(e.cutoff_hz), opening=e.direction == "in")
        elif e.type == "only_808":
            for k in harmonic:
                mute(out[k], s, t, sr)
            keep_lows(out["drums"], s, t, sr)
        elif e.type == "drop_out":
            if e.keep_808:
                keep_lows(out["drums"], s, t, sr)
            else:
                mute(out["drums"], s, t, sr)
        elif e.type == "beat_stop":
            for lane in e.stems:
                for k in harmonic if lane == "music" else [lane]:
                    mute(out[k], s, t, sr)
    for e in sorted(
        (e for e in events if e.type in ("riser", "producer_tag")), key=lambda e: e.start_beat
    ):
        s, t = tl.span(e)
        if e.type == "riser":
            rng = np.random.default_rng(int(e.id, 16) if _is_hex(e.id) else 0)
            shot = synth_riser(max(t - s, 1), sr, e.riser_kind, rng)
            gain = music_ref * 10 ** (e.gain_db / 20)
            out["music"][s:t] += (shot * gain)[:, None]
        elif e.type == "producer_tag" and assets and e.asset in assets:
            clip = assets[e.asset] * 10 ** (e.gain_db / 20)
            end = min(len(out["music"]), s + len(clip))
            out["music"][s:end] += clip[: end - s]
    return out


def _is_hex(text: str) -> bool:
    try:
        int(text, 16)
        return True
    except ValueError:
        return False
