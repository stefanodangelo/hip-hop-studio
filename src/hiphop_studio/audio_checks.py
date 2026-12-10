"""Cheap sanity checks on generated audio, so a "successful" job that produced silence is flagged."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

SILENT_DBFS = -60.0


@dataclass(frozen=True)
class AudioStats:
    duration_s: float
    sample_rate: int
    channels: int
    rms_dbfs: float
    peak_dbfs: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _db(x: float) -> float:
    return -120.0 if x <= 1e-6 else round(20 * math.log10(x), 1)


def analyze(path: Path | str) -> AudioStats:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if data.size == 0:
        return AudioStats(0.0, int(sr), int(data.shape[1]), -120.0, -120.0)
    rms = float(np.sqrt(np.mean(np.square(data, dtype=np.float64))))
    peak = float(np.max(np.abs(data)))
    return AudioStats(
        duration_s=round(len(data) / sr, 2),
        sample_rate=int(sr),
        channels=int(data.shape[1]),
        rms_dbfs=_db(rms),
        peak_dbfs=_db(peak),
    )


def same_audio(a: Path | str, b: Path | str, tol: float = 1e-3) -> bool:
    """True when two files carry the same samples (an edit that changed nothing)."""
    da, sra = sf.read(str(a), dtype="float32", always_2d=True)
    db, srb = sf.read(str(b), dtype="float32", always_2d=True)
    if sra != srb or da.shape[1] != db.shape[1]:
        return False
    if abs(len(da) - len(db)) > sra * 0.05:
        return False
    n = min(len(da), len(db))
    if n == 0:
        return False
    return float(np.max(np.abs(da[:n] - db[:n]))) < tol


def findings(
    stats: AudioStats, expected_s: float | None = None, tolerance: float = 0.15
) -> list[str]:
    notes: list[str] = []
    if stats.rms_dbfs < SILENT_DBFS:
        notes.append(f"output is near-silent (RMS {stats.rms_dbfs} dBFS)")
    if stats.peak_dbfs >= -0.1:
        notes.append(f"output clips (peak {stats.peak_dbfs} dBFS)")
    if expected_s and abs(stats.duration_s - expected_s) > expected_s * tolerance:
        notes.append(f"duration {stats.duration_s}s differs from the expected {expected_s:g}s")
    return notes
