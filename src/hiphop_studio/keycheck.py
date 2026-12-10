"""Rough key and mode estimate from the audio itself (Krumhansl-Schmuckler on a chromagram).

This is the "Mario guard": the first workflows asked for a dark minor beat and got the relative
major (C major instead of A minor), which sounds like game music. The estimate is a heuristic
and can be wrong on sparse or bass-only audio, so it only raises a warning. It never blocks a take."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
N_FFT = 32768
MIN_HZ, MAX_HZ = 60.0, 2000.0


@dataclass(frozen=True)
class KeyEstimate:
    root: str
    mode: str  # "major" or "minor"
    confidence: float  # best correlation, -1 to 1
    mode_margin: float  # best minor correlation minus best major correlation

    @property
    def name(self) -> str:
        return f"{self.root} {self.mode}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.name,
            "mode": self.mode,
            "confidence": round(self.confidence, 3),
            "mode_margin": round(self.mode_margin, 3),
        }


def chromagram(samples: np.ndarray, sr: int, max_seconds: float = 30.0) -> np.ndarray:
    """12-bin pitch-class energy, averaged over time (magnitude square root to tame the 808)."""
    x = samples[: int(sr * max_seconds)].astype("float64")
    if len(x) < N_FFT:
        x = np.pad(x, (0, N_FFT - len(x)))
    window = np.hanning(N_FFT)
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    band = (freqs >= MIN_HZ) & (freqs <= MAX_HZ)
    midi = 69 + 12 * np.log2(freqs[band] / 440.0)
    pitch_class = np.round(midi).astype(int) % 12
    chroma = np.zeros(12)
    for start in range(0, len(x) - N_FFT + 1, N_FFT // 2):
        mag = np.sqrt(np.abs(np.fft.rfft(x[start : start + N_FFT] * window)))[band]
        chroma += np.bincount(pitch_class, weights=mag, minlength=12)
    return chroma


def estimate_from_chroma(chroma: np.ndarray) -> KeyEstimate:
    if not np.any(chroma) or np.std(chroma) == 0:
        return KeyEstimate("C", "major", 0.0, 0.0)
    best = {"major": (-2.0, 0), "minor": (-2.0, 0)}
    for mode, profile in (("major", MAJOR), ("minor", MINOR)):
        for root in range(12):
            corr = float(np.corrcoef(chroma, np.roll(profile, root))[0, 1])
            if corr > best[mode][0]:
                best[mode] = (corr, root)
    mode = "minor" if best["minor"][0] >= best["major"][0] else "major"
    corr, root = best[mode]
    return KeyEstimate(NOTES[root], mode, corr, best["minor"][0] - best["major"][0])


def estimate_key(path: Path | str) -> KeyEstimate:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return estimate_from_chroma(chromagram(data.mean(axis=1), sr))


def relative_major(root: str) -> str:
    return NOTES[(NOTES.index(root) + 3) % 12]


def compare_to_brief(est: KeyEstimate, wanted_key: str) -> dict[str, Any]:
    """Describe how the estimate relates to the requested key, in plain words."""
    wanted_root, wanted_mode = wanted_key.split()
    info = est.to_dict()
    info["wanted"] = wanted_key
    if est.mode == wanted_mode:
        info["verdict"] = "ok"
        info["message"] = f"Sounds {est.mode} as asked" + (
            "" if est.root == wanted_root else f" (centre closer to {est.name})"
        )
    elif wanted_mode == "minor" and est.mode == "major":
        relative = est.root == relative_major(wanted_root)
        info["verdict"] = "drift"
        info["message"] = f"Sounds major ({est.name}), not {wanted_key}" + (
            ": the relative major, the usual cause of a game-music sound" if relative else ""
        )
    else:
        info["verdict"] = "drift"
        info["message"] = f"Sounds {est.mode} ({est.name}), but {wanted_key} was asked"
    return info


# -- Harmony Check (R6) ---------------------------------------------------------------------
# Minor and its relative major use the same seven notes, so the whole-mix key estimate flips
# between them easily. The check asks the one question that matters for a dark beat: does the
# music sit closer to the asked minor key or to its relative major? It looks at the Music lane
# only (drums and vocals would blur the pitch content).
PAIR_MARGIN = 0.02


def _corr(chroma: np.ndarray, profile: np.ndarray, root: int) -> float:
    if not np.any(chroma) or np.std(chroma) == 0:
        return 0.0
    return float(np.corrcoef(chroma, np.roll(profile, root))[0, 1])


def relative_minor(root: str) -> str:
    return NOTES[(NOTES.index(root) + 9) % 12]


def harmony_check(
    samples: np.ndarray, sr: int, wanted_key: str, lane: str = "mix"
) -> dict[str, Any]:
    """Score the asked key against its relative key on `samples` (mono). The result keeps the
    fields of `compare_to_brief` and adds both scores, the lane that was checked and, when the
    two score within a hair of each other, the verdict "unsure"."""
    chroma = chromagram(samples, sr)
    info = compare_to_brief(estimate_from_chroma(chroma), wanted_key)
    root, mode = wanted_key.split()
    if mode == "minor":
        asked = _corr(chroma, MINOR, NOTES.index(root))
        other_name = f"{relative_major(root)} major"
        other = _corr(chroma, MAJOR, NOTES.index(relative_major(root)))
    else:
        asked = _corr(chroma, MAJOR, NOTES.index(root))
        other_name = f"{relative_minor(root)} minor"
        other = _corr(chroma, MINOR, NOTES.index(relative_minor(root)))
    margin = asked - other
    info["lane"] = lane
    info["asked_score"] = round(asked, 3)
    info["relative_score"] = round(other, 3)
    info["relative"] = other_name
    where = "the music" if lane != "mix" else "the mix"
    if not np.any(chroma):
        info["verdict"], info["message"] = "unsure", f"No pitched sound in {where} to judge."
    elif margin >= PAIR_MARGIN:
        info["verdict"] = "ok"
        info["message"] = f"{where.capitalize()} sits in {wanted_key}, not {other_name}"
    elif margin <= -PAIR_MARGIN:
        info["verdict"] = "drift"
        info["message"] = f"{where.capitalize()} leans to {other_name} more than {wanted_key}"
    else:
        info["verdict"] = "unsure"
        info["message"] = f"{wanted_key} and {other_name} score about the same: listen for it"
    return info
