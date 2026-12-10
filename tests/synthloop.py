"""A synthetic soul loop for sample-mode tests: a kick on every beat and an A minor chord."""

import numpy as np


def soul_loop(bpm=90, bars=2, sr=44100, repeats=4, chord=(220.0, 261.63, 329.63), lead_in=0.0):
    beat = 60 / bpm
    n = int(sr * beat * 4 * bars * repeats)
    x = np.zeros(n)
    for b in range(4 * bars * repeats):
        s = int(b * beat * sr)
        k = min(n - s, int(0.25 * sr))
        tt = np.arange(k) / sr
        amp = 1.0 if b % 4 == 0 else 0.55
        x[s : s + k] += (
            amp * np.sin(2 * np.pi * (60 + 80 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 12)
        )
        k2 = min(n - s, int(beat * sr * 0.95))
        tt = np.arange(k2) / sr
        for f in chord:
            x[s : s + k2] += 0.15 * np.sin(2 * np.pi * f * tt) * np.exp(-tt * 2.5)
    x = np.concatenate([np.zeros(int(lead_in * sr)), x])
    return np.stack([x, x], 1).astype("float32") * 0.6, sr
