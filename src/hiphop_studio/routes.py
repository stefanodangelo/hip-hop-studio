"""R1 REST routes under /api: meta and presets, preview, projects, takes, audio, export."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .analysis import analyse_take
from .arrangement import (
    EVENT_INFO,
    LANE_LABELS,
    LANES,
    MAX_TOTAL_BARS,
    STOP_LENGTHS,
    SUPPORTED_EVENTS,
    TEMPLATES,
    VOCAL_LANES,
    Arrangement,
    template,
)
from .banned import filter_text
from .beat_switch import BeatSwitchService, SwitchSpec
from .brief import MAX_INSTRUMENTS, Brief
from .config import Settings
from .engine_manager import EngineManager
from .export import FORMATS, ExportUnavailable, export_take
from .features import AVAILABLE_FROM, FEATURES, RELEASE, unsupported
from .harmony import options as harmony_options
from .importer import ImportService
from .keycheck import NOTES
from .phrases import (
    ADLIB_DELIVERY,
    ADLIB_DENSITY,
    DEFAULT_VOICE,
    INSTRUMENT_GROUPS,
    INSTRUMENTS,
    LEAD_DELIVERY,
    PRESETS,
    SECTION_LABELS,
    SUBGENRE_LABELS,
    VOCALISM_DELIVERY,
    VOCALISM_KIND,
    VOICE_PRESETS,
)
from .projects import NotFound, ProjectError, ProjectStore, Rating, Song, Take, slugify
from .prompt import SKETCH_BARS, build_prompt, preset_brief
from .regions import CONTEXT_BARS
from .render import stems_zip
from .sample_service import SampleService
from .sample_service import ready as sample_ready
from .separate import Separation
from .sketch import SketchService
from .songrender import ASSET_LIMITS, SongRenderer
from .studio import MAX_REGION_BARS, PRESET_BY_ID, StudioService, preset_summary
from .vocal_import import VocalImportService
from .vocals import LAYER_LABEL, LAYERS, MAX_VOCAL_BARS, Overrides, VocalService, ready
from .waveform import peaks

OPTIONS: dict[str, list[dict[str, str]]] = {
    "feel": [
        {"id": "normal", "label": "Normal"},
        {"id": "half_time", "label": "Half-time"},
        {"id": "double_time", "label": "Double-time"},
    ],
    "key_colour": [
        {"id": "dark_minor", "label": "Dark minor"},
        {"id": "phrygian_dark", "label": "Phrygian-dark"},
        {"id": "soulful_major", "label": "Soulful major"},
    ],
    "backbeat": [{"id": "clap", "label": "Clap"}, {"id": "snare", "label": "Snare"}],
    "hats": [
        {"id": "eighths", "label": "8ths"},
        {"id": "sixteenths", "label": "16ths"},
        {"id": "triplet_rolls", "label": "Triplet rolls"},
        {"id": "drill_slides", "label": "Drill slides"},
    ],
    "bass808": [
        {"id": "long", "label": "Long"},
        {"id": "sliding", "label": "Sliding"},
        {"id": "distorted", "label": "Distorted"},
        {"id": "none", "label": "None (bass guitar)"},
    ],
}
KEY_ROOTS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


class NewProject(BaseModel):
    title: str = Field("", max_length=80)
    subgenre: str = "trap"


class Rename(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class GenerateRequest(BaseModel):
    takes: int | None = Field(None, ge=1, le=4)


class EditRequest(BaseModel):
    preset: str | None = None
    prompt: str = Field("", max_length=300)
    start_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)
    end_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)
    lanes: list[str] | None = None
    count: int = Field(2, ge=1, le=4)


class CopyRequest(BaseModel):
    source_start: int = Field(ge=1, le=MAX_TOTAL_BARS)
    target_start: int = Field(ge=1, le=MAX_TOTAL_BARS)
    bars: int = Field(ge=1, le=MAX_REGION_BARS)
    lanes: list[str] | None = None


class SectionsRequest(BaseModel):
    sections: list[dict[str, Any]] = Field(min_length=1, max_length=64)


class RearrangeRequest(BaseModel):
    # indexes into the take's sections: a section may repeat (to add one) or be left out
    order: list[int] = Field(min_length=1, max_length=64)
    smooth: bool = True  # repaint the bars around each new join so the song flows across it
    fresh: list[int] = Field(default_factory=list, max_length=64)  # positions made as new music


class VocalRequest(BaseModel):
    layer: str | None = None  # None with no preset: the whole vocal plan
    preset: str | None = None
    start_bar: int | None = Field(None, ge=1, le=MAX_TOTAL_BARS)
    end_bar: int | None = Field(None, ge=1, le=MAX_TOTAL_BARS)
    count: int = Field(1, ge=1, le=4)
    # section id to lead lyrics, from the Studio: the whole run, with the lead singing these words
    lyrics: dict[str, str] | None = Field(None, max_length=64)


class VocalsOnRequest(BaseModel):
    on: bool


class ClearRequest(BaseModel):
    layer: str
    start_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)
    end_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)


class MoveRequest(BaseModel):
    from_lane: str
    to_lane: str
    start_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)
    end_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)


class OwnLeadRequest(BaseModel):
    asset: str
    start_bar: int = Field(1, ge=1, le=MAX_TOTAL_BARS)
    gain_db: float = Field(0.0, ge=-24.0, le=12.0)


class SelectSample(BaseModel):
    file: str


class GenerateSample(BaseModel):
    description: str = Field("", max_length=300)
    count: int = Field(1, ge=1, le=3)


class InstrumentRequest(BaseModel):
    instrument: str
    start_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)
    end_bar: int = Field(ge=1, le=MAX_TOTAL_BARS)
    count: int = Field(1, ge=1, le=4)


class RatingRequest(BaseModel):
    rating: Rating | None = None


class ImportRequest(BaseModel):
    file: str
    bpm: float = Field(ge=60, le=200)
    first_beat_s: float = Field(ge=0)


class VocalAnalyseRequest(BaseModel):
    asset: str
    mode: str = "song"  # "song": isolate the vocals first; "vocals": the file is just vocals


class VocalImportRequest(VocalAnalyseRequest):
    lane: str = "lead"
    # bar `src_bar` of the file, counted from `first_beat_s` at `file_bpm`, lands on `dst_bar`
    first_beat_s: float = Field(0.0, ge=-600, le=600)
    file_bpm: float = Field(ge=30, le=400)
    src_bar: int = Field(1, ge=1, le=512)
    dst_bar: int = Field(1, ge=1, le=MAX_TOTAL_BARS)
    src_from: int | None = Field(None, ge=1, le=512)
    src_to: int | None = Field(None, ge=1, le=512)
    nudge_ms: float = Field(0.0, ge=-4000, le=4000)
    gain_db: float = Field(0.0, ge=-24.0, le=12.0)
    pitch: int = Field(0, ge=-12, le=12)
    replace: bool = True  # False: on top of what the lane holds there


def build_router(
    store: ProjectStore,
    service: SketchService,
    manager: EngineManager,
    backend: str,
    studio: StudioService,
    renderer: SongRenderer,
    vocals: VocalService,
    settings: Settings,
    samples: SampleService,
    importer: ImportService,
    separation: Separation,
    vocal_import: VocalImportService,
) -> APIRouter:
    router = APIRouter(prefix="/api")
    switcher = BeatSwitchService(studio)

    def guard(fn):  # noqa: ANN001, ANN202 - tiny error-mapping helper
        try:
            return fn()
        except NotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except ProjectError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/meta")
    def meta() -> dict[str, Any]:
        vocals_ok, vocals_why = ready(settings, backend)
        return {
            "release": RELEASE,
            "features": FEATURES,
            "available_from": AVAILABLE_FROM,
            "sketch_bars": SKETCH_BARS,
            "max_instruments": MAX_INSTRUMENTS,
            "subgenres": [{"id": k, "label": v} for k, v in SUBGENRE_LABELS.items()],
            "instrument_groups": INSTRUMENT_GROUPS,
            "instruments": [
                {"id": k, "label": v.label, "group": v.group} for k, v in INSTRUMENTS.items()
            ],
            "options": OPTIONS,
            "key_roots": KEY_ROOTS,
            "presets": {k: preset_brief(k).model_dump() for k in PRESETS},
            "export_formats": list(FORMATS),
            "harmony": harmony_options(),
            "minimax": {
                "ready": bool(settings.minimax_api_key),
                "model": settings.minimax_model,
                "why": "" if settings.minimax_api_key else "set HHS_MINIMAX_API_KEY in .env",
                "can_split_vocals": bool(settings.acestep_base_model),
            },
            "sample": {
                "available": FEATURES["sample"],
                "can_build": sample_ready(settings, backend)[0],
                "why": sample_ready(settings, backend)[1],
                "can_generate": backend == "acestep-api",
                "flips": [
                    {"id": "loop", "label": "Loop as is"},
                    {"id": "chop", "label": "Chop and re-sequence"},
                    {"id": "reverse", "label": "Reverse"},
                ],
                "times": [
                    {"id": "normal", "label": "Normal"},
                    {"id": "half", "label": "Half time"},
                    {"id": "double", "label": "Double time"},
                ],
                "cleans": [
                    {"id": "none", "label": "As recorded"},
                    {"id": "no_drums", "label": "Without drums"},
                ],
                "loop_bars": [1, 2, 4, 8],
                "key_roots": list(NOTES),
            },
            "separation": separation.status(),
            "vocals": {
                "available": vocals_ok,
                "why": vocals_why,
                "path": settings.vocal_path,
                "voices": [
                    {"id": k, "label": v[0], "phrase": v[1]} for k, v in VOICE_PRESETS.items()
                ],
                "default_voice": DEFAULT_VOICE,
                "layers": [{"id": k, "label": LAYER_LABEL[k]} for k in LAYERS],
                "lead_delivery": [{"id": k, "label": v[0]} for k, v in LEAD_DELIVERY.items()],
                "adlib_density": [{"id": k, "label": v[0]} for k, v in ADLIB_DENSITY.items()],
                "adlib_delivery": [{"id": k, "label": v[0]} for k, v in ADLIB_DELIVERY.items()],
                "vocalism_kind": [{"id": k, "label": v[0]} for k, v in VOCALISM_KIND.items()],
                "vocalism_delivery": [
                    {"id": k, "label": v[0]} for k, v in VOCALISM_DELIVERY.items()
                ],
                "max_bars": MAX_VOCAL_BARS,
            },
            "studio": {
                "presets": preset_summary(vocals_ok, vocals_why),
                "max_region_bars": MAX_REGION_BARS,
                "context_bars": CONTEXT_BARS,
            },
            "arrangement": {
                "max_total_bars": MAX_TOTAL_BARS,
                "events": [
                    {"id": k, **v, "supported": k in SUPPORTED_EVENTS}
                    for k, v in EVENT_INFO.items()
                ],
                "section_kinds": [{"id": k, "label": v} for k, v in SECTION_LABELS.items()],
                "lanes": [{"id": k, "label": LANE_LABELS[k]} for k in LANES],
                "templates": [
                    {"id": k, "label": v["label"], "arrangement": template(k).model_dump()}
                    for k, v in TEMPLATES.items()
                ],
                "stop_lengths": list(STOP_LENGTHS),
            },
            "engine": manager.status(backend),
        }

    @router.post("/preview")
    def preview(brief: Brief) -> dict[str, Any]:
        """What the engine will be told, without making any audio."""
        prompt = build_prompt(brief)
        return {
            "caption": prompt.caption,
            "lyrics": prompt.lyrics,
            "bpm": prompt.bpm,
            "key": prompt.key,
            "duration_s": prompt.duration_s,
            "removed": prompt.removed,
            "unsupported": unsupported(brief),
        }

    @router.post("/filter-text")
    def filter_notes(payload: dict[str, str]) -> dict[str, Any]:
        clean, removed = filter_text(payload.get("text", ""), payload.get("subgenre", "trap"))
        return {"text": clean, "removed": removed}

    @router.get("/projects")
    def list_projects() -> list[dict[str, Any]]:
        return [
            {
                "id": s.id,
                "title": s.title,
                "subgenre": s.brief.subgenre,
                "updated_at": s.updated_at,
                "takes": len(s.takes),
                "takes_ok": sum(t.status == "ok" for t in s.takes),
                "kept": sum(t.rating == "keep" for t in s.takes),
            }
            for s in store.list()
        ]

    @router.post("/projects", status_code=201)
    def create_project(req: NewProject) -> Song:
        if req.subgenre not in PRESETS:
            raise HTTPException(422, f"unknown subgenre {req.subgenre!r}")
        title = req.title.strip() or f"{SUBGENRE_LABELS[req.subgenre]} beat"
        return store.create(title, preset_brief(req.subgenre))

    @router.get("/projects/{song_id}")
    def get_project(song_id: str) -> Song:
        return guard(lambda: store.load(song_id))

    @router.put("/projects/{song_id}/brief")
    def put_brief(song_id: str, brief: Brief) -> Song:
        problems = unsupported(brief)
        if problems:
            raise HTTPException(422, "; ".join(problems))

        def change(s: Song) -> None:
            if s.brief.sample.mode != "none":
                # the Sample screen owns the sample, the tempo and the key while a sample is in use
                brief.sample = s.brief.sample
                brief.bpm, brief.key_root, brief.key_colour = (
                    s.brief.bpm,
                    s.brief.key_root,
                    s.brief.key_colour,
                )
                brief.instruments, brief.lead = [], None
                brief.engine = "acestep"
            elif brief.sample.mode != "none" or brief.sample.file:
                raise ProjectError("use the Sample tab to pick a sample")
            s.brief = brief

        return guard(lambda: store.update(song_id, change))

    @router.patch("/projects/{song_id}")
    def rename(song_id: str, req: Rename) -> Song:
        return guard(
            lambda: store.update(song_id, lambda s: setattr(s, "title", req.title.strip()))
        )

    @router.delete("/projects/{song_id}", status_code=204)
    def delete_project(song_id: str) -> None:
        guard(lambda: store.delete(song_id))

    @router.post("/projects/{song_id}/generate", status_code=202)
    def generate(song_id: str, req: GenerateRequest | None = None) -> Song:
        return guard(lambda: service.generate(song_id, req.takes if req else None))

    @router.put("/projects/{song_id}/arrangement")
    def put_arrangement(song_id: str, arrangement: Arrangement) -> Song:
        problems = arrangement.problems()
        for e in arrangement.events:
            if e.type not in SUPPORTED_EVENTS:
                info = EVENT_INFO[e.type]
                problems.append(
                    f"{info['label']}: {info['help']}"
                    if info.get("where") == "studio"
                    else f"{info['label']} arrives in {info['release']}."
                )
            if e.type == "producer_tag" and not any(
                a["name"] == e.asset for a in renderer.list_assets(song_id)
            ):
                problems.append(f"the tag file {e.asset!r} has not been uploaded")
        if problems:
            raise HTTPException(422, "; ".join(problems))
        return guard(
            lambda: store.update(song_id, lambda s: setattr(s, "arrangement", arrangement))
        )

    @router.post("/projects/{song_id}/generate-song", status_code=202)
    def generate_song(song_id: str, req: GenerateRequest | None = None) -> Song:
        return guard(lambda: service.generate_song(song_id, req.takes if req else None))

    @router.post("/projects/{song_id}/takes/{take_id}/edit", status_code=202)
    def edit_take(song_id: str, take_id: str, req: EditRequest) -> Song:
        return guard(
            lambda: studio.edit(
                song_id, take_id, req.preset, req.prompt, req.start_bar, req.end_bar, req.lanes,
                req.count,
            )
        )  # fmt: skip

    @router.post("/projects/{song_id}/takes/{take_id}/beat-switch", status_code=202)
    def beat_switch(song_id: str, take_id: str, req: SwitchSpec) -> Song:
        return guard(lambda: switcher.switch(song_id, take_id, req))

    @router.post("/projects/{song_id}/takes/{take_id}/copy", status_code=201)
    def copy_section(song_id: str, take_id: str, req: CopyRequest) -> Song:
        return guard(
            lambda: studio.copy_section(
                song_id, take_id, req.source_start, req.target_start, req.bars, req.lanes
            )
        )

    @router.put("/projects/{song_id}/takes/{take_id}/sections")
    def set_sections(song_id: str, take_id: str, req: SectionsRequest) -> Song:
        return guard(lambda: studio.set_sections(song_id, take_id, req.sections))

    @router.post("/projects/{song_id}/takes/{take_id}/rearrange", status_code=202)
    def rearrange(song_id: str, take_id: str, req: RearrangeRequest) -> Song:
        return guard(lambda: studio.rearrange(song_id, take_id, req.order, req.smooth, req.fresh))

    @router.post("/projects/{song_id}/takes/{take_id}/vocals", status_code=202)
    def make_vocals(song_id: str, take_id: str, req: VocalRequest) -> Song:
        label, layer, overrides = "Vocals from the plan", req.layer, None
        if req.preset:
            preset = PRESET_BY_ID.get(req.preset)
            if preset is None or preset.job != "vocal":
                raise HTTPException(409, "that preset does not make vocals")
            if req.start_bar is None or req.end_bar is None:
                raise HTTPException(409, "select the bars to change")
            label, layer = preset.label, preset.layer
            overrides = Overrides(**dict(preset.overrides))
        elif layer is not None:
            label = f"{LAYER_LABEL.get(layer, layer)} from the plan"
        elif req.lyrics is not None:
            label = "Vocals from your lyrics"
        return guard(
            lambda: vocals.run(
                song_id,
                take_id,
                layer,
                label,
                req.start_bar,
                req.end_bar,
                overrides,
                req.count,
                lyrics=req.lyrics,
            )
        )

    @router.post("/projects/{song_id}/takes/{take_id}/vocals/clear", status_code=201)
    def clear_vocals(song_id: str, take_id: str, req: ClearRequest) -> Song:
        return guard(lambda: vocals.clear(song_id, take_id, req.layer, req.start_bar, req.end_bar))

    @router.post("/projects/{song_id}/takes/{take_id}/vocals/move", status_code=201)
    def move_vocals(song_id: str, take_id: str, req: MoveRequest) -> Song:
        return guard(
            lambda: vocals.move(
                song_id, take_id, req.from_lane, req.to_lane, req.start_bar, req.end_bar
            )
        )

    @router.post("/projects/{song_id}/takes/{take_id}/vocals/split", status_code=201)
    def split_vocals(song_id: str, take_id: str) -> Song:
        return guard(lambda: vocals.split_and_mute(song_id, take_id))

    @router.put("/projects/{song_id}/takes/{take_id}/vocals/on")
    def vocals_on(song_id: str, take_id: str, req: VocalsOnRequest) -> Song:
        return guard(lambda: vocals.set_vocals_on(song_id, take_id, req.on))

    @router.post("/projects/{song_id}/takes/{take_id}/own-lead", status_code=201)
    def own_lead(song_id: str, take_id: str, req: OwnLeadRequest) -> Song:
        return guard(
            lambda: vocals.place_lead(song_id, take_id, req.asset, req.start_bar, req.gain_db)
        )

    @router.get("/projects/{song_id}/sample")
    def sample_state(song_id: str) -> dict[str, Any]:
        return guard(lambda: samples.state(song_id))

    @router.post("/projects/{song_id}/sample/select")
    def sample_select(song_id: str, req: SelectSample) -> dict[str, Any]:
        guard(lambda: samples.select(song_id, req.file))
        return samples.state(song_id)

    @router.post("/projects/{song_id}/sample/config")
    def sample_config(song_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        guard(lambda: samples.configure(song_id, patch))
        return samples.state(song_id)

    @router.post("/projects/{song_id}/sample/generate", status_code=202)
    def sample_generate(song_id: str, req: GenerateSample) -> dict[str, Any]:
        guard(lambda: samples.generate(song_id, req.description, req.count))
        return samples.state(song_id)

    @router.post("/projects/{song_id}/sample/clear")
    def sample_clear(song_id: str) -> dict[str, Any]:
        guard(lambda: samples.clear(song_id))
        return samples.state(song_id)

    @router.get("/projects/{song_id}/sample/preview")
    def sample_preview(song_id: str, v: str = "") -> FileResponse:  # noqa: ARG001
        return FileResponse(guard(lambda: samples.preview_path(song_id)), media_type="audio/wav")

    @router.post("/projects/{song_id}/takes/{take_id}/instrument", status_code=202)
    def add_instrument(song_id: str, take_id: str, req: InstrumentRequest) -> Song:
        return guard(
            lambda: vocals.add_instrument(
                song_id, take_id, req.instrument, req.start_bar, req.end_bar, req.count
            )
        )

    @router.get("/projects/{song_id}/assets")
    def list_assets(song_id: str) -> list[dict[str, object]]:
        guard(lambda: store.load(song_id))
        return renderer.list_assets(song_id)

    @router.post("/projects/{song_id}/assets", status_code=201)
    async def upload_asset(
        song_id: str,
        file: UploadFile = File(...),  # noqa: B008
        kind: str = "tag",
    ) -> dict[str, object]:
        guard(lambda: store.load(song_id))
        if kind not in ASSET_LIMITS:
            raise HTTPException(422, "kind must be tag, vocal, sample or song")
        content = await file.read()
        return guard(
            lambda: renderer.save_asset(song_id, file.filename or "tag.wav", content, kind)
        )

    @router.post("/projects/{song_id}/takes/{take_id}/vocals/import/analyse")
    def analyse_vocals(song_id: str, take_id: str, req: VocalAnalyseRequest) -> dict[str, Any]:
        return guard(lambda: vocal_import.analyse(song_id, take_id, req.asset, req.mode))

    @router.post("/projects/{song_id}/takes/{take_id}/vocals/import", status_code=202)
    def import_vocals(song_id: str, take_id: str, req: VocalImportRequest) -> Song:
        return guard(lambda: vocal_import.start(song_id, take_id, **req.model_dump()))

    @router.post("/imports", status_code=201)
    async def new_import(
        file: UploadFile = File(...),  # noqa: B008
        title: str = Form(""),  # noqa: B008
        subgenre: str = Form("trap"),  # noqa: B008
    ) -> dict[str, Any]:
        if subgenre not in PRESETS:
            raise HTTPException(422, f"unknown subgenre {subgenre!r}")
        content = await file.read()
        return guard(lambda: importer.create(title, subgenre, file.filename or "song.wav", content))

    @router.get("/projects/{song_id}/import/analysis")
    def import_analysis(song_id: str, file: str, bpm: float | None = None) -> dict[str, Any]:
        if bpm is not None and not 30 <= bpm <= 400:
            raise HTTPException(422, "that tempo is out of range")
        return guard(lambda: importer.analysis(song_id, file, bpm))

    @router.get("/projects/{song_id}/import/preview")
    def import_preview(song_id: str, file: str, bpm: float, first_beat_s: float) -> Response:
        if not 30 <= bpm <= 400 or not 0 <= first_beat_s <= 600:
            raise HTTPException(422, "that tempo or first bar is out of range")
        data = guard(lambda: importer.preview(song_id, file, bpm, first_beat_s))
        return Response(data, media_type="audio/wav")

    @router.post("/projects/{song_id}/import", status_code=202)
    def run_import(song_id: str, req: ImportRequest) -> Song:
        return guard(lambda: importer.start(song_id, req.file, req.bpm, req.first_beat_s))

    @router.post("/projects/{song_id}/takes/{take_id}/rating")
    def rate(song_id: str, take_id: str, req: RatingRequest) -> Song:
        def change(s: Song) -> None:
            s.take(take_id).rating = req.rating

        return guard(lambda: store.update(song_id, change))

    @router.delete("/projects/{song_id}/takes/{take_id}")
    def delete_take(song_id: str, take_id: str) -> Song:
        return guard(lambda: service.delete_take(song_id, take_id))

    def _take_file(song_id: str, take_id: str):  # noqa: ANN202
        song = guard(lambda: store.load(song_id))
        take = guard(lambda: song.take(take_id))
        if take.status != "ok" or not take.file:
            raise HTTPException(409, "this take has no audio yet")
        if take.kind == "song":  # play and export the arranged mix, not the raw take
            path = guard(lambda: renderer.render_path(song, take))
            return song, take, path
        path = guard(lambda: store.resolve_file(song_id, take.file))
        if not path.is_file():
            raise HTTPException(404, "the audio file is missing from the project folder")
        return song, take, path

    def _practice(take: Take) -> bool:
        return bool(((take.analysis or {}).get("sample") or {}).get("practice_only"))

    def _practice_suffix(take: Take) -> str:
        quiet = "-instrumental" if any(x in VOCAL_LANES for x in take.muted) else ""
        return quiet + ("-practice-only" if _practice(take) else "")

    def _song_json(song: Song, take: Take) -> str:
        data = json.loads(song.model_dump_json())
        if _practice(take):
            data["practice_only"] = True
            data["practice_only_note"] = (
                "This take uses an uploaded sample. Sampling a released record needs permission "
                "from the owners of the recording and the composition before the song is released. "
                "Use a generated sample for a release. General information, not legal advice."
            )
        return json.dumps(data, indent=2)

    @router.get("/projects/{song_id}/takes/{take_id}/peaks")
    def take_peaks(song_id: str, take_id: str, n: int = 600) -> dict[str, Any]:
        """Waveform outlines for the timeline: the take's own audio and each of its lanes."""
        song = guard(lambda: store.load(song_id))
        take = guard(lambda: song.take(take_id))
        if take.status != "ok" or not take.file:
            raise HTTPException(409, "this take has no audio yet")
        n = max(50, min(4000, n))

        def one(rel: str) -> list[float] | None:
            path = guard(lambda: store.resolve_file(song_id, rel))
            return peaks(path, n) if path.is_file() else None

        lanes = {k: v for k, v in ((k, one(rel)) for k, rel in (take.lanes or {}).items()) if v}
        return {"n": n, "duration_s": take.duration_s, "mix": one(take.file), "lanes": lanes}

    @router.get("/projects/{song_id}/takes/{take_id}/analysis")
    def take_analysis(song_id: str, take_id: str) -> dict[str, Any]:
        """What can be measured about a finished take: levels by bar and lane, whether events
        landed, silence, clipping, edit seams. Measured, not heard."""
        song = guard(lambda: store.load(song_id))
        take = guard(lambda: song.take(take_id))
        if take.status != "ok" or not take.file:
            raise HTTPException(409, "this take has no audio yet")
        return guard(lambda: analyse_take(store, renderer, song, take))

    @router.get("/projects/{song_id}/takes/{take_id}/audio")
    def audio(song_id: str, take_id: str) -> FileResponse:
        _, _, path = _take_file(song_id, take_id)
        return FileResponse(path, media_type="audio/flac")

    @router.get("/projects/{song_id}/takes/{take_id}/export")
    def export(song_id: str, take_id: str, format: str = "wav") -> FileResponse:  # noqa: A002
        if format not in FORMATS:
            raise HTTPException(422, f"format must be one of {', '.join(FORMATS)}")
        song, take, path = _take_file(song_id, take_id)
        stem = f"{slugify(song.title)}-take-{take.number}{_practice_suffix(take)}"
        try:
            out = export_take(path, format, store.exports_dir(song_id), stem)
        except ExportUnavailable as exc:
            raise HTTPException(501, str(exc)) from exc
        return FileResponse(out, filename=re.sub(r"[^\w.-]", "_", out.name))

    @router.get("/projects/{song_id}/takes/{take_id}/stems")
    def stems(song_id: str, take_id: str) -> Response:
        song = guard(lambda: store.load(song_id))
        take = guard(lambda: song.take(take_id))
        if take.kind != "song" or take.status != "ok":
            raise HTTPException(409, "only finished song takes have stems")
        rendered, sr = guard(lambda: renderer.rendered(song, take))
        name = f"{slugify(song.title)}-take-{take.number}{_practice_suffix(take)}"
        data = stems_zip(rendered, sr, _song_json(song, take), name)
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}-stems.zip"'},
        )

    @router.post("/engine/start")
    def engine_start() -> dict[str, Any]:
        try:
            manager.ensure(backend)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(500, str(exc)) from exc
        return manager.status(backend)

    @router.post("/engine/stop")
    def engine_stop() -> dict[str, Any]:
        manager.stop()
        return manager.status(backend)

    return router
