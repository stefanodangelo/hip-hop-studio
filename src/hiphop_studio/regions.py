"""Bar regions and splicing, so an AI edit on a few bars leaves everything else untouched.

A region is a span of whole bars. The engine repaints it inside a window that adds one bar of
context on each side. Only the region is taken back: it is levelled to its surroundings, checked
for timing, and crossfaded in on the bar lines. Outside the crossfades the old audio is kept
sample for sample."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .tempomap import TempoMap

CONTEXT_BARS = 1  # bars of the song the engine hears on each side of the region
MAX_REGION_BARS = 16
XFADE_MS = 24.0  # crossfade centred on a bar line
MAX_SHIFT_MS = 50.0  # the largest timing error the splice will correct
MAX_GAIN = 2.0  # level match limit, about 6 dB


@dataclass(frozen=True)
class Region:
    start: int  # first bar, 1-based
    end: int  # last bar, inclusive

    @property
    def bars(self) -> int:
        return self.end - self.start + 1

    def check(self, total_bars: int) -> None:
        if self.start < 1 or self.end < self.start:
            raise ValueError("the region must start on bar 1 or later and end after it starts")
        if self.end > total_bars:
            raise ValueError(f"the region ends at bar {self.end}, the song has {total_bars} bars")
        if self.bars > MAX_REGION_BARS:
            raise ValueError(f"edit at most {MAX_REGION_BARS} bars at a time (this is {self.bars})")


def window_for(
    region: Region,
    total_bars: int,
    context: int = CONTEXT_BARS,
    tempo: TempoMap | None = None,
) -> Region:
    """The region plus its context bars, cut off at the song's ends. After a beat switch the
    window also stops at the switch, because the engine takes one tempo per job, and a region may
    not cross a switch at all."""
    first, last = 1, total_bars
    if tempo is not None:
        crossing = tempo.switches_in(region.start, region.end)
        if crossing:
            raise ValueError(
                f"bars {region.start}–{region.end} cross the beat switch at bar {crossing[0]}: "
                "edit each side on its own"
            )
        first, last = tempo.segment(region.start)
    return Region(max(first, region.start - context), min(last, region.end + context))


def bar_sample(bar: int, total_samples: int, total_bars: int | TempoMap) -> int:
    """Sample where the 1-based bar starts; bar total_bars + 1 is the end. Same rounding as
    fx.Timeline, so edits and events agree on where a bar line is. With a tempo map the bars are
    not all the same length; a plain bar count means one tempo."""
    if isinstance(total_bars, TempoMap):
        if total_bars.uniform_bpm is None:
            return total_bars.bar_sample(bar, total_samples)
        total_bars = total_bars.bars  # one tempo: the plain formula, so positions never change
    return int(round((bar - 1) * total_samples / total_bars))


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype="float64")))) if len(x) else 0.0


def _envelope(x: np.ndarray, sr: int) -> np.ndarray:
    """Loudness over time at about 1 kHz, for timing comparisons."""
    mono = np.abs(x.mean(axis=1) if x.ndim > 1 else x)
    step = max(1, sr // 1000)
    n = len(mono) // step
    env = mono[: n * step].reshape(n, step).mean(axis=1)
    return env - env.mean()


def measure_shift(old: np.ndarray, new: np.ndarray, sr: int) -> tuple[float, float]:
    """How late `new` is compared with `old` (seconds, negative = early), and how well they match
    (0 to 1). Both are the same stretch of the song, so any lag is a timing error."""
    a, b = _envelope(old, sr), _envelope(new, sr)
    n = min(len(a), len(b))
    if n < 200:
        return 0.0, 0.0
    a, b = a[:n], b[:n]
    max_lag = int(MAX_SHIFT_MS)
    best_lag, best = 0, -1.0
    denom = float(np.sqrt((a @ a) * (b @ b)))
    if denom <= 0:
        return 0.0, 0.0
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            c = float(a[: n - lag] @ b[lag:])
        else:
            c = float(a[-lag:] @ b[: n + lag])
        if c > best:
            best, best_lag = c, lag
    return best_lag / 1000.0, max(0.0, best / denom)


def shift_audio(x: np.ndarray, samples: int) -> np.ndarray:
    """Move audio earlier (negative) or later (positive), padding with silence."""
    if samples == 0:
        return x
    out = np.zeros_like(x)
    if samples > 0:
        out[samples:] = x[:-samples]
    else:
        out[:samples] = x[-samples:]
    return out


def level_gain(old_context: np.ndarray, new_context: np.ndarray) -> float:
    """Gain that makes the new audio as loud as the old around the region."""
    a, b = rms(old_context), rms(new_context)
    if a <= 1e-6 or b <= 1e-6:
        return 1.0
    return float(np.clip(a / b, 1.0 / MAX_GAIN, MAX_GAIN))


def splice(
    old: np.ndarray, new_window: np.ndarray, window_start: int, start: int, end: int, sr: int
) -> np.ndarray:
    """Replace old[start:end] with the matching part of new_window (which begins at sample
    window_start of the song). The two are crossfaded over XFADE_MS centred on each edge that has
    audio on both sides; the old audio is untouched beyond the fade."""
    out = old.copy()
    half = max(1, int(sr * XFADE_MS / 2000))
    wl, wr = window_start, window_start + len(new_window)
    lo = max(start, wl)
    hi = min(end, wr)
    if hi <= lo:
        return out
    out[lo:hi] = new_window[lo - wl : hi - wl]
    for edge, rising in ((start, True), (end, False)):
        if (rising and start <= 0) or (not rising and end >= len(old)):
            continue
        a, b = edge - half, edge + half
        if a < wl or b > wr or a < 0 or b > len(old):
            continue  # no new audio on both sides of this edge
        t = np.linspace(0.0, np.pi / 2, b - a, dtype="float32")
        w_new = (np.sin(t) ** 2 if rising else np.cos(t) ** 2)[:, None]
        out[a:b] = old[a:b] * (1.0 - w_new) + new_window[a - wl : b - wl] * w_new
    return out
