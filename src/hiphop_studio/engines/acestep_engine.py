"""Engine adapter for ACE-Step 1.5's own REST API server (POST /release_task, POST /query_result).

Field names follow docs/en/API.md in the ACE-Step-1.5 repo. The documentation does not confirm
how lego/extract/complete select their track, so those field names come from settings
(HHS_ACESTEP_TRACK_FIELD, HHS_ACESTEP_COMPLETE_FIELD) and are recorded in every report."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings
from ..jobs import JobSpec, JobType
from .base import Engine, EngineError, RunOutput, UnsupportedJob

TURBO_STEPS = 8  # documented recommendation for turbo checkpoints
BASE_STEPS = 32  # documented range for base is 32-64


class AceStepEngine(Engine):
    name = "acestep-api"

    def __init__(
        self,
        settings: Settings,
        http: httpx.Client | None = None,
        poll_s: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        headers = (
            {"Authorization": f"Bearer {settings.acestep_api_key}"}
            if settings.acestep_api_key
            else {}
        )
        self.http = http or httpx.Client(
            base_url=settings.acestep_url, timeout=120.0, headers=headers
        )
        self.poll_s = poll_s
        self._sleep = sleep

    # -- capability --------------------------------------------------------------------------
    def supports(self, job_type: JobType) -> tuple[bool, str]:
        if job_type is JobType.SEPARATE:
            return False, "separation with RoFormer runs through ComfyUI; here use 'extract'"
        return True, ""

    def _model_name(self, spec: JobSpec) -> str | None:
        name = (
            self.settings.acestep_base_model
            if spec.model == "base"
            else self.settings.acestep_turbo_model
        )
        if spec.model == "base" and not name:
            raise UnsupportedJob(
                "HHS_ACESTEP_BASE_MODEL is not set (base model not downloaded or not named; "
                "run `hhs doctor` to list GET /v1/models)"
            )
        return name

    # -- request -----------------------------------------------------------------------------
    def build_fields(self, spec: JobSpec) -> dict[str, str]:
        s = self.settings
        fields: dict[str, str] = {
            "task_type": "text2music" if spec.type is JobType.GENERATE else spec.type.value,
            "prompt": spec.prompt,
            "lyrics": spec.lyrics,
            "seed": str(spec.seed),
            "use_random_seed": "false",
            "batch_size": "1",
            "audio_format": "flac",
            "thinking": "true" if s.acestep_thinking else "false",
            "inference_steps": str(BASE_STEPS if spec.model == "base" else TURBO_STEPS),
        }
        model = self._model_name(spec)
        if model:
            fields["model"] = model
        if spec.bpm:
            fields["bpm"] = str(spec.bpm)
        if spec.key:
            fields["key_scale"] = spec.key
        if spec.type is JobType.GENERATE:
            fields["audio_duration"] = f"{spec.duration_s:g}"
        if spec.type in {JobType.REPAINT, JobType.LEGO}:
            fields["repainting_start"] = f"{spec.start_s:g}"
            fields["repainting_end"] = f"{spec.end_s:g}"
            fields["chunk_mask_mode"] = "explicit"
        if spec.type is JobType.COVER:
            fields["audio_cover_strength"] = f"{spec.strength:g}"
        if spec.type in {JobType.LEGO, JobType.EXTRACT}:
            fields[s.acestep_track_field] = spec.track or ""
        if spec.type is JobType.COMPLETE:
            fields[s.acestep_complete_field] = json.dumps(list(spec.tracks))
        fields.update({k: str(v) for k, v in spec.extra.items()})
        return fields

    # -- responses ---------------------------------------------------------------------------
    @staticmethod
    def _unwrap(r: httpx.Response, what: str) -> Any:
        if r.status_code >= 400:
            raise EngineError(f"{what} -> HTTP {r.status_code}: {r.text[:800]}")
        body = r.json()
        if isinstance(body, dict) and body.get("error"):
            raise EngineError(f"{what} -> {body['error']}")
        return body.get("data", body) if isinstance(body, dict) else body

    def _submit(self, spec: JobSpec, fields: dict[str, str]) -> str:
        files = None
        if spec.source_audio is not None:
            path = Path(spec.source_audio)
            files = {"src_audio": (path.name, path.read_bytes(), "application/octet-stream")}
        r = self.http.post("/release_task", data=fields, files=files)
        data = self._unwrap(r, "POST /release_task")
        task_id = data.get("task_id") if isinstance(data, dict) else None
        if not task_id:
            raise EngineError(f"POST /release_task returned no task_id: {str(data)[:300]}")
        return str(task_id)

    def _poll(self, task_id: str) -> list[dict[str, Any]]:
        deadline = time.monotonic() + self.settings.job_timeout_s
        while True:
            r = self.http.post("/query_result", json={"task_id_list": [task_id]})
            data = self._unwrap(r, "POST /query_result")
            entry = next(
                (
                    e
                    for e in (data if isinstance(data, list) else [])
                    if e.get("task_id") == task_id
                ),
                None,
            )
            if entry is not None:
                status = entry.get("status")
                if status == 2:
                    raise EngineError(f"ACE-Step task failed: {str(entry.get('result'))[:500]}")
                if status == 1:
                    result = entry.get("result")
                    parsed = json.loads(result) if isinstance(result, str) else result
                    return parsed if isinstance(parsed, list) else [parsed]
            if time.monotonic() > deadline:
                raise EngineError(
                    f"timed out after {self.settings.job_timeout_s:g}s waiting for task {task_id}"
                )
            self._sleep(self.poll_s)

    def run(self, spec: JobSpec, out_dir: Path) -> RunOutput:
        spec.validate()
        ok, why = self.supports(spec.type)
        if not ok:
            raise UnsupportedJob(why)
        fields = self.build_fields(spec)
        task_id = self._submit(spec, fields)
        results = self._poll(task_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        outputs: list[Path] = []
        for i, item in enumerate(results):
            url = (item or {}).get("file")
            if not url:
                continue
            r = self.http.get(url)
            if r.status_code >= 400:
                raise EngineError(f"GET {url} -> HTTP {r.status_code}")
            target = out_dir / f"{spec.display.replace('/', '_')}_{task_id[:8]}_{i}.flac"
            target.write_bytes(r.content)
            outputs.append(target)
        if not outputs:
            raise EngineError(
                f"task {task_id} finished without an audio file: {str(results)[:300]}"
            )
        return RunOutput(outputs, submitted={"task_id": task_id, **fields})

    # -- info --------------------------------------------------------------------------------
    def models(self) -> dict[str, Any]:
        return self._unwrap(self.http.get("/v1/models"), "GET /v1/models")

    def describe(self) -> dict[str, Any]:
        info: dict[str, Any] = {"url": self.settings.acestep_url}
        try:
            info["models"] = self.models()
        except (EngineError, httpx.HTTPError) as exc:
            info["models_error"] = str(exc)
        return info
