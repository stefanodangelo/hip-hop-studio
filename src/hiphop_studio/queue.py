"""One job at a time: the GPU holds a single model set, so jobs queue instead of overlapping."""

from __future__ import annotations

import queue
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .engines.base import Engine
from .jobs import JobResult, JobSpec
from .runner import run_job


@dataclass
class JobRecord:
    id: str
    backend: str
    spec: JobSpec
    status: str = "queued"  # queued, running, ok, failed, skipped
    result: JobResult | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "backend": self.backend,
            "type": self.spec.type.value,
            "label": self.spec.display,
            "status": self.status,
            "result": self.result.to_dict() if self.result else None,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


class JobQueue:
    def __init__(
        self,
        engines: dict[str, Engine],
        out_dir: Path,
        read_vram: Callable[[], int | None],
        interval: float = 0.5,
    ) -> None:
        self._engines = engines
        self._out_dir = out_dir
        self._read_vram = read_vram
        self._interval = interval
        self._records: dict[str, JobRecord] = {}
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._loop, name="job-queue", daemon=True)
        self._worker.start()

    def submit(self, backend: str, spec: JobSpec) -> str:
        if backend not in self._engines:
            raise KeyError(backend)
        record = JobRecord(id=uuid.uuid4().hex[:12], backend=backend, spec=spec)
        with self._lock:
            self._records[record.id] = record
        self._queue.put(record.id)
        return record.id

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            return self._records.get(job_id)

    def all(self) -> list[JobRecord]:
        with self._lock:
            return sorted(self._records.values(), key=lambda r: r.created_at)

    def close(self) -> None:
        self._queue.put(None)
        self._worker.join(timeout=5)

    def _loop(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            record = self.get(job_id)
            if record is None:
                continue
            record.status = "running"
            result = run_job(
                self._engines[record.backend],
                record.spec,
                self._out_dir / record.backend,
                self._read_vram,
                self._interval,
            )
            record.result = result
            record.finished_at = time.time()
            record.status = result.status
