"""Peaks for drawing waveforms: the loudest sample in each of n equal slices of a file."""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
import soundfile as sf

_CACHE: OrderedDict[tuple[str, int, int], list[float]] = OrderedDict()
_LOCK = threading.Lock()
_KEEP = 128


def peaks(path: Path, n: int) -> list[float]:
    """n values from 0 to 1, one per slice of the file, mono (the louder channel)."""
    n = max(1, int(n))
    key = (str(path), path.stat().st_mtime_ns, n)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    data, _sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = np.abs(data).max(axis=1) if len(data) else np.zeros(1, dtype="float32")
    edges = np.linspace(0, len(mono), n + 1).astype(int)
    out = [
        float(mono[a:b].max()) if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:], strict=True)
    ]
    out = [round(min(1.0, x), 3) for x in out]
    with _LOCK:
        _CACHE[key] = out
        while len(_CACHE) > _KEEP:
            _CACHE.popitem(last=False)
    return out
