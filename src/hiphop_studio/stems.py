"""Split a beat into the two R2 lanes, Drums + 808 and Music, with no model and no GPU.

Method: harmonic/percussive separation on the spectrogram (median filters), then the low end of
the harmonic part (the 808 and bass) is moved to the drums lane. The two lanes are a complementary
split of the same spectrogram, so they add back to the original almost exactly.

This is a fallback. RoFormer 4-stem separation through ComfyUI gives cleaner lanes and replaces
this behind the same function once its node schema is known (see docs/R0.md)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import ndimage, signal

N_FFT = 2048
HOP = 512
KERNEL = 17  # median filter length in frames (time) and bins (frequency)
LOW_EDGE_HZ = (120.0, 260.0)  # below: 808 and bass go to the drums lane; above: music


@dataclass
class Split:
    drums: np.ndarray  # Drums + 808
    music: np.ndarray
    leftover_pct: float  # how much of the mix is missing from drums + music, in percent
    method: str = "hpss"

    def to_dict(self) -> dict[str, Any]:
        return {"method": self.method, "leftover_pct": round(self.leftover_pct, 3)}


def _low_mask(freqs: np.ndarray) -> np.ndarray:
    lo, hi = LOW_EDGE_HZ
    return np.clip((hi - freqs) / (hi - lo), 0.0, 1.0)  # 1 below lo, 0 above hi, linear between


def split_drums_music(audio: np.ndarray, sr: int) -> Split:
    """`audio` is (samples, channels) float32. Returns two arrays of the same shape."""
    n = len(audio)
    mono = audio.mean(axis=1)
    freqs, _, zm = signal.stft(mono, sr, nperseg=N_FFT, noverlap=N_FFT - HOP)
    mag = np.abs(zm)
    harm = ndimage.median_filter(mag, size=(1, KERNEL), mode="nearest")
    perc = ndimage.median_filter(mag, size=(KERNEL, 1), mode="nearest")
    h2, p2 = harm**2, perc**2
    mask_h = h2 / (h2 + p2 + 1e-12)  # soft masks that sum to one
    low = _low_mask(freqs)[:, None]
    mask_music = mask_h * (1.0 - low)
    mask_drums = 1.0 - mask_music  # percussive + the low end of the harmonic part

    drums = np.zeros_like(audio)
    music = np.zeros_like(audio)
    for ch in range(audio.shape[1]):
        _, _, z = signal.stft(audio[:, ch], sr, nperseg=N_FFT, noverlap=N_FFT - HOP)
        _, d = signal.istft(z * mask_drums, sr, nperseg=N_FFT, noverlap=N_FFT - HOP)
        _, m = signal.istft(z * mask_music, sr, nperseg=N_FFT, noverlap=N_FFT - HOP)
        drums[:, ch] = _fit(d, n)
        music[:, ch] = _fit(m, n)
    rest = audio - drums - music
    leftover = 100.0 * float(np.sqrt(np.mean(rest**2)) / (np.sqrt(np.mean(audio**2)) + 1e-12))
    return Split(drums, music, leftover)


def _fit(x: np.ndarray, n: int) -> np.ndarray:
    return x[:n] if len(x) >= n else np.pad(x, (0, n - len(x)))
