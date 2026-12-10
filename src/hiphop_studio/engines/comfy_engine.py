"""Engine adapter that runs jobs as ComfyUI API-format workflow templates."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from ..config import Settings
from ..jobs import JobSpec, JobType
from .base import Engine, EngineError, RunOutput, UnsupportedJob
from .comfy_client import ComfyClient
from .templates import LintIssue, bind, lint, load_template


class ComfyEngine(Engine):
    name = "comfyui"

    def __init__(self, client: ComfyClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings

    def template_path(self, job_type: JobType) -> Path:
        return self.settings.workflows_dir / "comfy" / f"{job_type.value}.json"

    def supports(self, job_type: JobType) -> tuple[bool, str]:
        path = self.template_path(job_type)
        if path.is_file():
            return True, ""
        return False, (
            f"no template workflows/comfy/{path.name} "
            "(build it from `hhs comfy inspect`, see workflows/comfy/README.md)"
        )

    def params_for(self, spec: JobSpec, job_id: str, uploaded: str | None) -> dict[str, Any]:
        s = self.settings
        checkpoint = s.comfy_base_checkpoint if spec.model == "base" else s.comfy_checkpoint
        if not checkpoint:
            raise UnsupportedJob("HHS_COMFY_BASE_CHECKPOINT is not set (base model not downloaded)")
        return {
            "checkpoint": checkpoint,
            "tags": spec.prompt,
            "lyrics": spec.lyrics,
            "seed": spec.seed,
            "duration": spec.duration_s,
            "bpm": spec.bpm or 120,
            "keyscale": spec.key or "E minor",
            "timesignature": "4",
            "language": "en",
            "source_audio": uploaded or "",
            "start_s": spec.start_s,
            "end_s": spec.end_s,
            "track": spec.track or "",
            "tracks": ",".join(spec.tracks),
            "strength": spec.strength,
            "filename_prefix": f"hhs/{job_id}",
            "job_id": job_id,
            **spec.extra,
        }

    def run(self, spec: JobSpec, out_dir: Path) -> RunOutput:
        spec.validate()
        ok, why = self.supports(spec.type)
        if not ok:
            raise UnsupportedJob(why)
        template = load_template(self.template_path(spec.type))
        job_id = uuid.uuid4().hex[:8]
        uploaded = self.client.upload_audio(spec.source_audio) if spec.source_audio else None
        params = self.params_for(spec, job_id, uploaded)
        graph = bind(template, params)
        prompt_id = self.client.queue_prompt(graph)
        entry = self.client.wait(prompt_id, self.settings.job_timeout_s)
        files = self.client.audio_files(entry)
        if not files:
            raise EngineError(
                f"ComfyUI finished prompt {prompt_id} without audio output; "
                "the template needs a Save Audio node"
            )
        out_dir.mkdir(parents=True, exist_ok=True)
        outputs: list[Path] = []
        for i, f in enumerate(files):
            suffix = Path(f["filename"]).suffix or ".flac"
            target = out_dir / f"{spec.display.replace('/', '_')}_{job_id}_{i}{suffix}"
            target.write_bytes(self.client.download(f))
            outputs.append(target)
        submitted = {k: v for k, v in params.items() if k != "lyrics" or v}
        return RunOutput(outputs, submitted={"prompt_id": prompt_id, **submitted})

    def release_memory(self) -> None:
        self.client.free()

    def preflight(self) -> dict[str, list[LintIssue]]:
        """Lint every template on disk against this ComfyUI's node schemas."""
        info = self.client.object_info()
        report: dict[str, list[LintIssue]] = {}
        for job_type in JobType:
            path = self.template_path(job_type)
            if path.is_file():
                report[path.name] = lint(load_template(path), info)
        return report

    def describe(self) -> dict[str, Any]:
        stats = self.client.system_stats()
        system = stats.get("system", {})
        devices = stats.get("devices", [])
        return {
            "comfyui_version": system.get("comfyui_version"),
            "python": system.get("python_version"),
            "devices": [
                {
                    "name": d.get("name"),
                    "vram_total_mib": round(d.get("vram_total", 0) / 1024**2),
                }
                for d in devices
            ],
        }
