"""GPU memory sampling. Uses nvidia-smi so it sees every process on the card, not just ours."""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable
from typing import Any

Runner = Callable[..., Any]


def _smi(args: list[str], run: Runner = subprocess.run) -> str | None:
    try:
        cp = run(["nvidia-smi", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if cp.returncode != 0:
        return None
    return cp.stdout


def read_vram_used_mib(index: int = 0, run: Runner = subprocess.run) -> int | None:
    out = _smi([f"--id={index}", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], run)
    if not out:
        return None
    try:
        return int(out.strip().splitlines()[0].strip())
    except (ValueError, IndexError):
        return None


def gpu_info(index: int = 0, run: Runner = subprocess.run) -> dict[str, Any]:
    """Name, total memory and driver of the GPU, or {} when nvidia-smi is unavailable."""
    out = _smi(
        [
            f"--id={index}",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ],
        run,
    )
    if not out:
        return {}
    try:
        name, total, driver = (p.strip() for p in out.strip().splitlines()[0].split(","))
        return {"name": name, "memory_total_mib": int(total), "driver": driver}
    except ValueError:
        return {}


class VramSampler:
    """Context manager that records baseline and peak VRAM use (MiB) while a job runs."""

    def __init__(self, read: Callable[[], int | None], interval: float = 0.5) -> None:
        self._read = read
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.baseline: int | None = None
        self.peak: int | None = None

    def _sample(self) -> None:
        value = self._read()
        if value is not None and (self.peak is None or value > self.peak):
            self.peak = value

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self._sample()

    def __enter__(self) -> VramSampler:
        self.baseline = self._read()
        self.peak = self.baseline
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._interval * 4 + 1)
        self._sample()
