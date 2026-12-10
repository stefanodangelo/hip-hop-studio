"""The R0 spike: run every job type once per engine, log time and VRAM, and say what to decide.

R0 exists to settle three questions from the plan, using the real GPU:
  1. Which engine runs the ACE-Step jobs: ComfyUI, or ACE-Step's own API server?
  2. Can vocal layers (lead, ad-libs) be generated one at a time?
  3. Does "complete" work, or do we fall back to sequential "lego" jobs?
The decisions below are mechanical (did the job run?). Quality still needs listening.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .engines.base import Engine
from .engines.process import ManagedProcess
from .jobs import JobResult, JobSpec, JobType, bar_seconds
from .runner import run_job

TRAP_PROMPT = (
    "dark trap beat, 140 BPM, half-time feel, heavy sliding 808 bass, crisp hi-hat rolls, "
    "minor key, sparse plucked bell lead, no vocals"
)

# What to listen for in each output, shown in the report's checklist.
LISTEN_FOR = {
    "generate": "Dark trap with 808, hats and a bell. Not eerie, not game-like.",
    "repaint": "Only bars 5-8 changed, harder drums, no click at the seams.",
    "cover": "Same musical skeleton as the source, new boom-bap sound.",
    "separate": "Clean split (vocals / drums / bass / other), nothing missing in the sum.",
    "extract/drums": "Only drums, no melody or bass left over.",
    "lego/strings": "The beat unchanged, plus dark staccato strings in bars 5-8.",
    "lego/backing_vocals": "Short hype ad-libs added over the beat, no lead rap.",
    "lego/vocals": "A lead rap vocal added over the beat, beat unchanged.",
    "complete": "Bass and strings built around the drums, in key and on tempo.",
}

CORE_LABELS = ("generate", "repaint", "extract/drums", "lego/strings", "complete")


def default_jobs(bpm: int = 140, duration_s: float = 30.0) -> list[JobSpec]:
    bar = bar_seconds(bpm)
    start, end = round(4 * bar, 2), round(8 * bar, 2)  # bars 5 to 8
    common = {"bpm": bpm, "key": "E minor", "seed": 7}
    return [
        JobSpec(
            JobType.GENERATE, prompt=TRAP_PROMPT, duration_s=duration_s, label="generate", **common
        ),
        JobSpec(
            JobType.REPAINT,
            prompt="harder drums, aggressive hi-hats",
            start_s=start,
            end_s=end,
            label="repaint",
            **common,
        ),
        JobSpec(
            JobType.COVER,
            prompt="boom bap, dusty drums, warm vinyl",
            strength=0.7,
            label="cover",
            **common,
        ),
        JobSpec(JobType.SEPARATE, label="separate"),
        JobSpec(JobType.EXTRACT, track="drums", model="base", label="extract/drums", **common),
        JobSpec(
            JobType.LEGO,
            track="strings",
            prompt="dark staccato strings",
            start_s=start,
            end_s=end,
            model="base",
            label="lego/strings",
            **common,
        ),
        JobSpec(
            JobType.LEGO,
            track="backing_vocals",
            prompt="hype ad-libs, rap",
            lyrics="(yeah) (let's go) (uh)",
            model="base",
            label="lego/backing_vocals",
            **common,
        ),
        JobSpec(
            JobType.LEGO,
            track="vocals",
            prompt="rap vocal, confident",
            lyrics="[verse]\nCold nights, city lights, I'm on my way",
            model="base",
            label="lego/vocals",
            **common,
        ),
        JobSpec(
            JobType.COMPLETE,
            tracks=("bass", "strings"),
            prompt="dark trap, bass and strings",
            model="base",
            label="complete",
            **common,
        ),
    ]


def select_jobs(jobs: list[JobSpec], only: list[str] | None) -> list[JobSpec]:
    """Keep jobs whose label, label prefix ("lego") or type matches one of `only`."""
    if not only:
        return jobs
    wanted = {o.strip() for o in only if o.strip()}
    return [
        j
        for j in jobs
        if j.display in wanted or j.display.split("/")[0] in wanted or j.type.value in wanted
    ]


@dataclass
class Backend:
    engine: Engine
    process: ManagedProcess | None = None


@dataclass
class SpikeReport:
    started_at: str
    gpu: dict[str, Any] = field(default_factory=dict)
    engines: dict[str, Any] = field(default_factory=dict)
    results: list[JobResult] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "gpu": self.gpu,
            "engines": self.engines,
            "results": [r.to_dict() for r in self.results],
            "decisions": self.decisions,
        }

    def write(self, out_dir: Path) -> tuple[Path, Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path, md_path = out_dir / "report.json", out_dir / "report.md"
        json_path.write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        md_path.write_text(render_markdown(self), encoding="utf-8")
        return json_path, md_path


def _resolve_source(
    spec: JobSpec, produced: dict[str, Path], user_source: Path | None
) -> Path | None:
    if spec.type is JobType.GENERATE:
        return None
    if spec.type is JobType.COMPLETE:
        return produced.get("extract/drums") or user_source or produced.get("generate")
    return user_source or produced.get("generate")


def run_spike(
    backends: list[Backend],
    jobs: list[JobSpec],
    out_dir: Path,
    read_vram: Callable[[], int | None],
    gpu: dict[str, Any] | None = None,
    interval: float = 0.5,
    source: Path | None = None,
    log: Callable[[str], None] = print,
) -> SpikeReport:
    report = SpikeReport(started_at=datetime.now().isoformat(timespec="seconds"), gpu=gpu or {})
    produced: dict[str, Path] = {}

    for backend in backends:
        engine = backend.engine
        try:
            if backend.process is not None:
                log(f"[{engine.name}] starting engine ...")
                backend.process.start()
            report.engines[engine.name] = engine.describe()
        except Exception as exc:  # noqa: BLE001
            log(f"[{engine.name}] engine unavailable: {exc}")
            report.engines[engine.name] = {"error": str(exc)}
            for spec in jobs:
                report.results.append(
                    JobResult(
                        type=spec.type,
                        backend=engine.name,
                        label=spec.display,
                        status="failed",
                        error=f"engine did not start: {exc}",
                    )
                )
            continue

        try:
            for spec in jobs:
                src = _resolve_source(spec, produced, source)
                if spec.type is not JobType.GENERATE and src is None:
                    report.results.append(
                        JobResult(
                            type=spec.type,
                            backend=engine.name,
                            label=spec.display,
                            status="skipped",
                            error="no source audio yet (generate must succeed first, or pass --source)",
                        )
                    )
                    continue
                run_spec = dataclasses.replace(spec, source_audio=src)
                log(f"[{engine.name}] {spec.display} ...")
                result = run_job(engine, run_spec, out_dir / engine.name, read_vram, interval)
                log(
                    f"[{engine.name}] {spec.display}: {result.status}"
                    + (f" in {result.seconds}s" if result.seconds is not None else "")
                    + (f" ({result.error.splitlines()[0][:120]})" if result.error else "")
                )
                report.results.append(result)
                if result.status == "ok":
                    produced.setdefault(spec.display, Path(result.outputs[0]))
        finally:
            if backend.process is not None:
                backend.process.stop()  # free the GPU before the next engine starts

    report.decisions = recommend(report.results, report.gpu)
    return report


# --- decisions -----------------------------------------------------------------------------------
def _where(results: list[JobResult], label: str) -> list[str]:
    return sorted({r.backend for r in results if r.label == label and r.status == "ok"})


def recommend(results: list[JobResult], gpu: dict[str, Any]) -> list[str]:
    out: list[str] = []
    backends = sorted({r.backend for r in results})

    # 1. Engine
    complete = [b for b in backends if all(b in _where(results, label) for label in CORE_LABELS)]
    if "comfyui" in complete:
        out.append(
            "ENGINE: all five core jobs run through ComfyUI. Keep ComfyUI as the engine "
            "(plan unchanged)."
        )
    elif "acestep-api" in complete:
        out.append(
            "ENGINE: only the ACE-Step API server runs all five core jobs. Use it as the engine "
            "for ACE-Step jobs and keep ComfyUI for MiniMax (R6) and RoFormer separation. On "
            "12 GB the app must stop one server before using the other."
        )
    else:
        missing = {
            b: [label for label in CORE_LABELS if b not in _where(results, label)] for b in backends
        }
        detail = "; ".join(f"{b} lacks {', '.join(m)}" for b, m in missing.items() if m)
        out.append(
            "ENGINE: no single engine runs all five core jobs yet "
            f"({detail}). Fix the blockers listed under Failures, or combine engines per job."
        )

    # 2. Vocal layers
    vocals, backing = _where(results, "lego/vocals"), _where(results, "lego/backing_vocals")
    both = sorted(set(vocals) & set(backing))
    if both:
        out.append(
            f"VOCAL LAYERS: lead and ad-libs can be generated as separate tracks via "
            f"{', '.join(both)}. R4 can use one job per layer. Confirm by ear that each file "
            "holds only the requested layer."
        )
    else:
        out.append(
            "VOCAL LAYERS: per-layer generation did not run for both lead and ad-libs. "
            "Fallback for R4: generate all vocals in one job (ad-libs in parentheses in the "
            "lyrics) and split lead from backing with a karaoke model."
        )

    # 3. Complete
    where_complete = _where(results, "complete")
    if where_complete:
        out.append(
            f"COMPLETE: runs via {', '.join(where_complete)}. R5 can build around a sample in one job."
        )
    else:
        out.append(
            "COMPLETE: did not run. Fallback for R5: run lego for drums, then lego for the 808, "
            "one after the other, over the sample."
        )

    # 4. Separation
    if _where(results, "separate"):
        out.append(
            f"SEPARATION: RoFormer split works via {', '.join(_where(results, 'separate'))}."
        )
    elif _where(results, "extract/drums"):
        out.append(
            "SEPARATION: no RoFormer template ran. ACE-Step's extract task works as a stopgap "
            "(needs the base model loaded)."
        )
    else:
        out.append(
            "SEPARATION: neither RoFormer nor extract ran. Build workflows/comfy/separate.json "
            "from the `hhs comfy inspect` output."
        )

    # 5. VRAM
    peaks = [(r.peak_vram_mib, r) for r in results if r.peak_vram_mib is not None]
    total = gpu.get("memory_total_mib")
    if peaks:
        peak, worst = max(peaks, key=lambda p: p[0])
        text = f"VRAM: highest peak {peak} MiB ({worst.backend} {worst.label})"
        if total:
            text += f" of {total} MiB"
            if peak > 0.92 * total:
                text += ". That is within 8% of the card's limit: expect out-of-memory errors with other apps open"
        out.append(text + ".")
    else:
        out.append("VRAM: no readings (nvidia-smi unavailable), so peak memory is unmeasured.")

    out.append(
        "These decisions only reflect whether jobs ran. Listen to the files below to judge quality."
    )
    return out


# --- report --------------------------------------------------------------------------------------
def _cell(text: str, limit: int = 140) -> str:
    text = " ".join(text.split()).replace("|", "/")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_markdown(report: SpikeReport) -> str:
    gpu = report.gpu
    gpu_text = (
        f"{gpu.get('name', 'unknown GPU')}, {gpu.get('memory_total_mib', '?')} MiB, "
        f"driver {gpu.get('driver', '?')}"
        if gpu
        else "no GPU info (nvidia-smi unavailable)"
    )
    lines = [
        "# R0 engine spike report",
        "",
        f"Run: {report.started_at} · GPU: {gpu_text}",
        "",
        "## Results",
        "",
        "| Engine | Job | Status | Seconds | Peak VRAM (MiB) | VRAM added (MiB) | Notes |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report.results:
        added = (
            r.peak_vram_mib - r.baseline_vram_mib
            if r.peak_vram_mib is not None and r.baseline_vram_mib is not None
            else None
        )
        note = "; ".join(([r.error.splitlines()[0]] if r.error else []) + r.notes)
        lines.append(
            f"| {r.backend} | {r.label} | {r.status} | {'' if r.seconds is None else r.seconds} | "
            f"{'' if r.peak_vram_mib is None else r.peak_vram_mib} | "
            f"{'' if added is None else added} | {_cell(note)} |"
        )
    lines += ["", "## Decisions", ""] + [f"- {d}" for d in report.decisions]

    ok = [r for r in report.results if r.status == "ok"]
    if ok:
        lines += ["", "## Listening checklist", ""]
        for r in ok:
            lines.append(
                f"- {r.backend} / {r.label}: `{r.outputs[0]}`. {LISTEN_FOR.get(r.label, '')}".rstrip()
            )

    bad = [r for r in report.results if r.status != "ok"]
    if bad:
        lines += ["", "## Failures and skips", ""]
        for r in bad:
            lines += [
                f"### {r.backend} / {r.label} ({r.status})",
                "",
                "```",
                r.error or "(no message)",
                "```",
            ]
            if r.submitted:
                lines += [
                    "",
                    "Submitted:",
                    "",
                    "```json",
                    json.dumps(r.submitted, indent=2, default=str),
                    "```",
                ]
            lines.append("")

    submitted = [r for r in ok if r.submitted]
    if submitted:
        lines += ["## Fields sent by successful jobs", ""]
        for r in submitted:
            lines += [
                f"<details><summary>{r.backend} / {r.label}</summary>",
                "",
                "```json",
                json.dumps(r.submitted, indent=2, default=str),
                "```",
                "",
                "</details>",
                "",
            ]

    lines += [
        "## Engines",
        "",
        "```json",
        json.dumps(report.engines, indent=2, default=str),
        "```",
        "",
    ]
    return "\n".join(lines)
