"""Run one job on one engine, measuring time and VRAM, and turn any outcome into a JobResult."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from .audio_checks import analyze, findings, same_audio
from .engines.base import Engine, UnsupportedJob
from .jobs import JobResult, JobSpec, JobType
from .metrics import VramSampler


def run_job(
    engine: Engine,
    spec: JobSpec,
    out_dir: Path,
    read_vram: Callable[[], int | None],
    interval: float = 0.5,
) -> JobResult:
    result = JobResult(type=spec.type, backend=engine.name, label=spec.display, status="failed")

    supported, why = engine.supports(spec.type)
    if not supported:
        result.status, result.error = "skipped", why
        return result
    try:
        spec.validate()
    except ValueError as exc:
        result.status, result.error = "skipped", f"invalid job: {exc}"
        return result

    sampler = VramSampler(read_vram, interval)
    started = time.perf_counter()
    try:
        with sampler:
            output = engine.run(spec, out_dir)
        result.status = "ok"
        result.outputs = [str(p) for p in output.outputs]
        result.submitted = output.submitted
        result.notes = list(output.notes)
    except UnsupportedJob as exc:
        result.status, result.error = "skipped", str(exc)
    except Exception as exc:  # noqa: BLE001 - a spike reports every failure and keeps going
        result.error = f"{type(exc).__name__}: {exc}"
    finally:
        result.seconds = round(time.perf_counter() - started, 1)
        result.baseline_vram_mib = sampler.baseline
        result.peak_vram_mib = sampler.peak

    try:
        engine.release_memory()
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"release_memory failed: {exc}")

    if result.status == "ok":
        _check_audio(result, spec)
    return result


def _check_audio(result: JobResult, spec: JobSpec) -> None:
    first = Path(result.outputs[0])
    try:
        stats = analyze(first)
        result.audio = stats.to_dict()
        expected = spec.duration_s if spec.type is JobType.GENERATE else None
        if expected is None and spec.source_audio is not None:
            expected = analyze(spec.source_audio).duration_s
        result.notes.extend(findings(stats, expected))
        if spec.source_audio is not None and same_audio(first, spec.source_audio):
            result.notes.append("output is identical to the source: the task may have been ignored")
    except Exception as exc:  # noqa: BLE001
        result.notes.append(f"could not analyse output: {exc}")
