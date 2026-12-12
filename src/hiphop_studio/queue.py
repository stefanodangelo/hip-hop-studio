"""One job at a time: the GPU holds a single model set, so jobs queue instead of overlapping."""

from __future__ import annotations

import logging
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
    out_dir: Path | None = None  # where this job's audio goes (default: the queue's folder)
    before: Callable[[], None] | None = field(default=None, repr=False)  # e.g. start the engine
    on_start: Callable[[JobRecord], None] | None = field(default=None, repr=False)
    on_done: Callable[[JobRecord], None] | None = field(default=None, repr=False)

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

    def submit(
        self,
        backend: str,
        spec: JobSpec,
        *,
        out_dir: Path | None = None,
        before: Callable[[], None] | None = None,
        on_start: Callable[[JobRecord], None] | None = None,
        on_done: Callable[[JobRecord], None] | None = None,
    ) -> str:
        if backend not in self._engines:
            raise KeyError(backend)
        record = JobRecord(
            id=uuid.uuid4().hex[:12],
            backend=backend,
            spec=spec,
            out_dir=out_dir,
            before=before,
            on_start=on_start,
            on_done=on_done,
        )
        with self._lock:
            self._records[record.id] = record
        self._queue.put(record.id)
        return record.id

    def engine(self, backend: str) -> Engine | None:
        return self._engines.get(backend)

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
            self._call(record.on_start, record)
            try:
                if record.before is not None:
                    record.before()
            except Exception as exc:  # noqa: BLE001 - e.g. the engine would not start
                result = JobResult(
                    type=record.spec.type,
                    backend=record.backend,
                    label=record.spec.display,
                    status="failed",
                    error=f"{type(exc).__name__}: {exc}",
                )
            else:
                result = run_job(
                    self._engines[record.backend],
                    record.spec,
                    record.out_dir or self._out_dir / record.backend,
                    self._read_vram,
                    self._interval,
                )
            record.result = result
            record.finished_at = time.time()
            record.status = result.status
            self._call(record.on_done, record)

    @staticmethod
    def _call(hook: Callable[[JobRecord], None] | None, record: JobRecord) -> None:
        if hook is None:
            return
        try:
            hook(record)
        except Exception:  # noqa: BLE001 - a broken hook must not kill the worker thread
            logging.getLogger(__name__).exception("job hook failed")
