"""Minimal backend API for R0: health, engine control, job submission, latest spike report.
The real app API (projects, arrangement, takes) arrives from R1 on."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .access import token_guard
from .config import REPO_ROOT, Settings
from .draft import DraftService
from .engine_manager import EngineManager
from .engines import (
    AceStepEngine,
    ComfyClient,
    ComfyEngine,
    Engine,
    MiniMaxEngine,
    SeparatorEngine,
)
from .engines.process import ManagedProcess, acestep_process, comfy_process
from .guide import HelpService, LlmClient, build_help_router
from .importer import ImportService
from .jobs import JobSpec, JobType
from .metrics import gpu_info, read_vram_used_mib
from .projects import ProjectStore
from .queue import JobQueue
from .routes import build_router
from .sample_service import SampleService
from .separate import Separation
from .sketch import SketchService
from .songrender import SongRenderer
from .studio import StudioService
from .vocal_import import VocalImportService
from .vocals import VocalService


class JobRequest(BaseModel):
    backend: str
    type: JobType
    prompt: str = ""
    lyrics: str = ""
    duration_s: float = 30.0
    bpm: int | None = None
    key: str | None = None
    seed: int = 0
    source_audio: str | None = None
    start_s: float = 0.0
    end_s: float = -1.0
    track: str | None = None
    tracks: list[str] = Field(default_factory=list)
    model: str = "turbo"
    strength: float = 0.7
    label: str = ""

    def to_spec(self) -> JobSpec:
        return JobSpec(
            type=self.type,
            prompt=self.prompt,
            lyrics=self.lyrics,
            duration_s=self.duration_s,
            bpm=self.bpm,
            key=self.key,
            seed=self.seed,
            source_audio=Path(self.source_audio) if self.source_audio else None,
            start_s=self.start_s,
            end_s=self.end_s,
            track=self.track,
            tracks=tuple(self.tracks),
            model=self.model,
            strength=self.strength,
            label=self.label,
        )


def create_app(
    settings: Settings,
    engines: dict[str, Engine] | None = None,
    processes: dict[str, ManagedProcess] | None = None,
    web_dir: Path | None = None,
    help_llm: LlmClient | None = None,
) -> FastAPI:
    if engines is None:
        engines = {
            "comfyui": ComfyEngine(ComfyClient(settings.comfy_url), settings),
            "acestep-api": AceStepEngine(settings),
            "minimax-api": MiniMaxEngine(settings),
            "separator": SeparatorEngine(settings),
        }
    if processes is None:
        processes = {}
        for name, factory in (("comfyui", comfy_process), ("acestep-api", acestep_process)):
            try:
                processes[name] = factory(settings)
            except Exception:  # noqa: BLE001 - root not configured: engine can only be attached
                pass

    jobs = JobQueue(
        engines,
        settings.data_dir / "jobs",
        lambda: read_vram_used_mib(settings.gpu_index),
        settings.vram_poll_s,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        samples.close()
        importer.close()
        vocal_import.close()
        vocals.close()
        service.close()
        jobs.close()
        for proc in processes.values():
            proc.stop()

    app = FastAPI(title="HipHop Studio", lifespan=lifespan)
    if settings.access_token:
        app.middleware("http")(token_guard(settings.access_token))

    store = ProjectStore(settings.data_dir / "projects")
    store.recover_interrupted()
    manager = EngineManager(settings, processes)
    backend = settings.engine if settings.engine in engines else next(iter(engines))
    service = SketchService(store, jobs, manager, backend)
    renderer = SongRenderer(store)
    studio = StudioService(service, renderer)
    vocals = VocalService(studio, settings)
    samples = SampleService(service, renderer, settings)
    DraftService(service, settings)
    separation = Separation(service, settings)
    importer = ImportService(studio, separation)
    vocal_import = VocalImportService(studio, separation)
    app.include_router(
        build_router(
            store,
            service,
            manager,
            backend,
            studio,
            renderer,
            vocals,
            settings,
            samples,
            importer,
            separation,
            vocal_import,
        )  # fmt: skip
    )
    help_service = HelpService(settings, help_llm)
    app.include_router(build_help_router(help_service))
    app.state.help = help_service
    app.state.store, app.state.service, app.state.manager = store, service, manager
    app.state.studio, app.state.vocals, app.state.samples = studio, vocals, samples
    app.state.jobs = jobs

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "gpu": gpu_info(settings.gpu_index)}

    @app.get("/engines")
    def list_engines() -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in engines:
            proc = processes.get(name)
            out[name] = {
                "can_start": proc is not None,
                "ready": proc.is_ready() if proc else None,
                "supports": {t.value: engines[name].supports(t)[0] for t in JobType},
            }
        return out

    def _proc(name: str) -> ManagedProcess:
        proc = processes.get(name)
        if proc is None:
            raise HTTPException(404, f"{name}: no process configured (set its root in .env)")
        return proc

    @app.post("/engines/{name}/start")
    def start(name: str) -> dict[str, Any]:
        proc = _proc(name)
        try:
            proc.start()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(500, str(exc)) from exc
        return {"name": name, "ready": proc.is_ready(), "attached": proc.attached}

    @app.post("/engines/{name}/stop")
    def stop(name: str) -> dict[str, Any]:
        _proc(name).stop()
        return {"name": name, "stopped": True}

    @app.post("/jobs", status_code=202)
    def submit(req: JobRequest) -> dict[str, str]:
        if req.backend not in engines:
            raise HTTPException(404, f"unknown backend {req.backend!r}")
        spec = req.to_spec()
        try:
            spec.validate()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"id": jobs.submit(req.backend, spec)}

    @app.get("/jobs")
    def list_jobs() -> list[dict[str, Any]]:
        return [r.to_dict() for r in jobs.all()]

    @app.get("/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        record = jobs.get(job_id)
        if record is None:
            raise HTTPException(404, "unknown job")
        return record.to_dict()

    @app.get("/spike/latest")
    def latest_spike() -> dict[str, Any]:
        runs = sorted((settings.data_dir / "spike").glob("*/report.json"))
        if not runs:
            raise HTTPException(404, "no spike report yet (run `hhs spike run`)")
        return json.loads(runs[-1].read_text(encoding="utf-8"))

    dist = web_dir if web_dir is not None else REPO_ROOT / "web" / "dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:

        @app.get("/", include_in_schema=False)
        def no_web() -> dict[str, str]:
            return {"message": "Web app not built. Run `npm install && npm run build` in web/."}

    return app
