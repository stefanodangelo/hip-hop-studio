"""Finished songs made of synth audio, for the import and vocal tests.

The beat changes from part to part (different chords, so different waveforms), and the "voice" is a
pulsing tone at 2.2 kHz, inside the band the fake separator takes out."""

from __future__ import annotations

import io

import numpy as np
import soundfile as sf

from tests.synth import beat as synth_beat

SR = 44100
CHORDS = {
    "a": (220.0, 261.6, 329.6),
    "b": (174.6, 220.0, 349.2),
    "c": (196.0, 246.9, 293.7),
    "d": (146.8, 185.0, 220.0),
}


def beat_track(bpm: float, plan: str = "aabbccdd", bars_each: int = 2, seed: int = 3) -> np.ndarray:
    """`plan` names the chord of each block of `bars_each` bars. Exactly that many bars long, with a
    little noise melody per bar so that no two bars are the same audio."""
    bars = len(plan) * bars_each
    total = int(round(bars * 240 / bpm * SR))
    drums = synth_beat(bpm, bars, 0.0, SR, pad=False)[:total].astype("float64")
    t = np.arange(total) / SR
    bar = total / bars
    out = drums * 0.8
    rng = np.random.default_rng(seed)
    for i, name in enumerate(plan):
        a, b = int(i * bars_each * bar), int((i + 1) * bars_each * bar)
        chord = sum(0.08 * np.sin(2 * np.pi * f * t[a:b]) for f in CHORDS[name])
        out[a:b] += chord[:, None]
    note = int(60 / bpm / 2 * SR)
    for k in range(total // note):
        freq = float(rng.choice([392.0, 440.0, 523.3, 587.3, 659.3, 784.0]))
        a = k * note
        out[a : a + note] += (0.07 * np.sin(2 * np.pi * freq * t[a : a + note]))[:, None]
    return out.astype("float32")


def voice(
    n: int, start_s: float = 0.0, end_s: float | None = None, amp: float = 0.25
) -> np.ndarray:
    """A stereo "voice" sounding from start_s to end_s of a track `n` samples long."""
    t = np.arange(n) / SR
    env = (0.5 * (1 + np.sin(2 * np.pi * 1.37 * t))) ** 2
    x = amp * env * np.sin(2 * np.pi * 2200.0 * t)
    x[: int(start_s * SR)] = 0
    if end_s is not None:
        x[int(end_s * SR) :] = 0
    return np.stack([x, x], axis=1).astype("float32")


def wav_bytes(audio: np.ndarray, sr: int = SR) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.clip(audio, -1.0, 1.0), sr, format="WAV", subtype="PCM_24")
    return buf.getvalue()


def lead_in(audio: np.ndarray, seconds: float) -> np.ndarray:
    pad = np.zeros((int(round(seconds * SR)), audio.shape[1]), dtype="float32")
    return np.concatenate([pad, audio])
