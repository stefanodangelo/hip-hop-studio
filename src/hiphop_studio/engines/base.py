"""The contract every engine adapter implements."""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..jobs import JobSpec, JobType


class EngineError(RuntimeError):
    """A job or engine call failed."""


class UnsupportedJob(EngineError):
    """The engine cannot run this job type as configured (not a failure of the engine itself)."""


@dataclass
class RunOutput:
    outputs: list[Path]
    submitted: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


class Engine(abc.ABC):
    name: str

    @abc.abstractmethod
    def supports(self, job_type: JobType) -> tuple[bool, str]:
        """(True, "") when runnable, else (False, why not)."""

    @abc.abstractmethod
    def run(self, spec: JobSpec, out_dir: Path) -> RunOutput:
        """Run one job and write its audio into out_dir."""

    def release_memory(self) -> None:  # noqa: B027 - optional hook
        """Free model memory between jobs, where the engine allows it."""

    def describe(self) -> dict[str, Any]:
        """Version and model information for the report."""
        return {}
