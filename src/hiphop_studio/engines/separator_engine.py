"""Vocal separation with a dedicated model, run as a subprocess in a venv of its own.

It is an Engine like the others so separations wait their turn in the job queue: one job at a time
means a separation never shares the GPU with a generation."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ..config import Settings
from ..jobs import JobSpec, JobType
from .base import Engine, EngineError, RunOutput, UnsupportedJob

RUNNER = Path(__file__).resolve().parents[1] / "separator_runner" / "run.py"


class SeparatorEngine(Engine):
    name = "separator"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def supports(self, job_type: JobType) -> tuple[bool, str]:
        if job_type is not JobType.SEPARATE:
            return False, "the separator only separates"
        python = self.settings.separator_python
        if python is None:
            return False, "set HHS_SEPARATOR_PYTHON to the separator's Python"
        if not python.is_file():
            return False, f"HHS_SEPARATOR_PYTHON points to a missing file: {python}"
        return True, ""

    def run(self, spec: JobSpec, out_dir: Path) -> RunOutput:
        ok, why = self.supports(spec.type)
        if not ok:
            raise UnsupportedJob(why)
        out_dir.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="separate-", dir=out_dir))
        models = self.settings.separator_model_dir or self.settings.data_dir / "models"
        models.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        if self.settings.separator_device == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""
        command = [
            str(self.settings.separator_python), str(RUNNER), str(spec.source_audio), str(folder),
            self.settings.separator_model, str(models),
        ]  # fmt: skip
        try:
            done = subprocess.run(  # noqa: S603
                command, capture_output=True, text=True, errors="replace", env=env,
                timeout=self.settings.job_timeout_s, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            raise EngineError("the separator took too long") from None
        outputs = [folder / "vocals.flac", folder / "instrumental.flac"]
        if done.returncode != 0 or not all(p.is_file() for p in outputs):
            tail = " ".join((done.stderr or done.stdout or "").strip().splitlines()[-3:])
            raise EngineError(f"the separator failed: {tail[-400:] or done.returncode}")
        return RunOutput(outputs, {"model": self.settings.separator_model})

    def describe(self) -> dict[str, Any]:
        return {"model": self.settings.separator_model, "device": self.settings.separator_device}
