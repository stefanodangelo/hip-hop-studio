"""Synthetic beats for tests: kick, hats, an 808 and a chord pad at a chosen tempo."""

import numpy as np

SR = 44100


def beat(bpm: float, bars: int, offset: float = 0.0, sr: int = SR, pad: bool = True) -> np.ndarray:
    spb = 60.0 / bpm
    n = int((bars * 4 * spb + offset + 0.6) * sr)
    t = np.arange(n) / sr
    x = np.zeros(n)
    rng = np.random.default_rng(1)
    k = np.arange(int(0.18 * sr)) / sr
    for b in range(bars * 4):
        at = offset + b * spb
        i = int(at * sr)
        kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-k * 30)) * k) * np.exp(-k * 18)
        kick *= 1.0 if b % 4 == 0 else 0.55
        m = min(len(k), n - i)
        x[i : i + m] += kick[:m]
        for h in (0.0, 0.5):
            j = int((at + h * spb) * sr)
            m = int(0.03 * sr)
            if j + m < n:
                x[j : j + m] += 0.15 * rng.standard_normal(m) * np.exp(-np.arange(m) / (m / 6))
    if pad:
        chord = sum(0.07 * np.sin(2 * np.pi * f * t) for f in (220.0, 261.6, 329.6, 440.0, 880.0))
        x = x + chord
    return np.stack([x, x], axis=1).astype("float32")


def lanes(bpm: float, bars: int, sr: int = SR) -> dict[str, np.ndarray]:
    """Drums lane (kick + hats, exactly `bars` long) and music lane (a steady chord)."""
    total = int(round(bars * 240 / bpm * sr))
    drums = beat(bpm, bars, 0.0, sr, pad=False)[:total]
    t = np.arange(total) / sr
    chord = sum(
        0.1 * np.sin(2 * np.pi * f * t) for f in (220.0, 261.6, 329.6, 440.0, 2000.0, 6000.0)
    )
    music = np.stack([chord, chord], axis=1).astype("float32")
    return {"drums": drums, "music": music}
