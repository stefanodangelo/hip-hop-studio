"""The Sample screen's backend: load or make a loop, set it up, preview it, and build around it."""

from __future__ import annotations

import hashlib
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from . import samples as S
from .arrangement import SAMPLE_LANE
from .banned import filter_text
from .config import Settings
from .jobs import JobSpec, JobType
from .keycheck import NOTES
from .phrases import SUBGENRE_LABELS
from .projects import NotFound, ProjectError, Song, Take
from .prompt import EnginePrompt, key_for
from .sketch import SketchService
from .songrender import SAMPLE_PREFIX, SongRenderer

log = logging.getLogger(__name__)
GEN_PREFIX = "sample_gen_"
GEN_BARS = 8
SAMPLE_WORDS = "built around a sampled loop, drums and 808 added around the sample"
PATCH_KEYS = {
    "loop_start_s", "loop_bars", "time", "bpm_source", "bpm", "key", "pitch", "flip", "clean",
}  # fmt: skip


def ready(settings: Settings, backend: str) -> tuple[bool, str]:
    if backend != "acestep-api":
        return (
            False,
            "building around a sample runs through the ACE-Step API; set HHS_ENGINE=acestep-api",
        )
    if not settings.acestep_base_model:
        return (
            False,
            "building around a sample needs the ACE-Step base model; set HHS_ACESTEP_BASE_MODEL",
        )
    return True, ""


class SampleService:
    def __init__(self, sketch: SketchService, renderer: SongRenderer, settings: Settings) -> None:
        self.sketch = sketch
        self.store = sketch.store
        self.renderer = renderer
        self.settings = settings
        self.gen = S.GenState()
        self._runner = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sample")
        self._tmp: dict[str, Path] = {}
        sketch.sample = self

    def close(self) -> None:
        self._runner.shutdown(wait=False, cancel_futures=True)

    # -- helpers ---------------------------------------------------------------------------------
    @staticmethod
    def active(song: Song) -> bool:
        return song.brief.sample.mode != "none" and bool(song.brief.sample.file)

    def _path(self, song_id: str, name: str) -> Path:
        path = self.store.assets_dir(song_id) / name
        if not name.startswith(SAMPLE_PREFIX) or not path.is_file():
            raise ProjectError(f"{name!r} is not a sample file in this song")
        return path

    def _audio(self, song_id: str, name: str) -> np.ndarray:
        try:
            return S.read_sample(self._path(song_id, name))
        except S.SampleError as exc:
            raise ProjectError(str(exc)) from None

    def _save(self, song_id: str, spec_fields: dict[str, Any], sync_brief: bool = True) -> Song:
        """Store the sample settings, and the tempo and key they imply, in the Brief."""

        def change(s: Song) -> None:
            spec = s.brief.sample.model_copy(update=spec_fields)
            spec = type(spec).model_validate(spec.model_dump())  # runs the field limits
            spec.practice_only = spec.mode == "upload"
            s.brief.sample = spec
            if sync_brief and spec.mode != "none":
                plan = S.make_plan(spec)
                for k, v in S.brief_fields(spec, plan).items():
                    setattr(s.brief, k, v)
                s.brief.instruments, s.brief.lead = [], None  # added per section in the Studio
                s.brief.engine = "acestep"

        try:
            return self.store.update(song_id, change)
        except S.SampleError as exc:
            raise ProjectError(str(exc)) from None
        except ValueError as exc:
            raise ProjectError(str(exc)) from None

    # -- state -----------------------------------------------------------------------------------
    def state(self, song_id: str) -> dict[str, Any]:
        song = self.store.load(song_id)
        spec = song.brief.sample
        plan: dict[str, Any] | None = None
        error: str | None = None
        if self.active(song):
            try:
                plan = S.make_plan(spec).to_dict()
            except S.SampleError as exc:
                error = str(exc)
        ok, why = ready(self.settings, self.sketch.backend)
        files = [a for a in self.renderer.list_assets(song_id) if a["kind"] == "sample"]
        return {
            "sample": spec.model_dump(),
            "plan": plan,
            "error": error,
            "files": files,
            "generating": self.gen.get(song_id),
            "can_build": ok,
            "why": why,
            "brief": song.brief.model_dump(),
            "preview_key": self._preview_key(song) if plan else None,
        }

    # -- choosing and setting up -------------------------------------------------------------------
    def select(self, song_id: str, name: str) -> Song:
        audio = self._audio(song_id, name)
        if len(audio) / S.WORK_SR < 1.0:
            raise ProjectError("that sample is shorter than a second")
        info = S.analyse(audio)
        if info["bpm"] <= 0:
            raise ProjectError("no tempo could be found in that file. Is it a loop with a pulse?")
        bpm = info["bpm"]
        time = "double" if bpm < S.MIN_BPM else "half" if bpm > S.MAX_BPM else "normal"
        loops = info["loops"]
        bars = next((n for n in (2, 4, 1, 8) if str(n) in loops), 2)
        fields: dict[str, Any] = {
            "mode": "generate" if name.startswith(GEN_PREFIX) else "upload",
            "file": name,
            "detected_bpm": bpm,
            "bpm_confidence": info["bpm_confidence"],
            "detected_key": info["key"],
            "key_confidence": info["key_confidence"],
            "duration_s": info["duration_s"],
            "loops": loops,
            "loop_bars": bars,
            "loop_start_s": loops.get(str(bars), 0.0),
            "time": time,
            "bpm_source": None, "bpm": None, "key": None, "pitch": 0,
            "flip": "loop", "clean": "none",
        }  # fmt: skip
        return self._save(song_id, fields)

    def configure(self, song_id: str, patch: dict[str, Any]) -> Song:
        song = self.store.load(song_id)
        if not self.active(song):
            raise ProjectError("pick a sample file first")
        bad = set(patch) - PATCH_KEYS
        if bad:
            raise ProjectError(f"unknown sample settings: {', '.join(sorted(bad))}")
        spec = song.brief.sample
        fields = dict(patch)
        if fields.get("key"):
            root, _, mode = str(fields["key"]).partition(" ")
            if root not in NOTES or mode not in ("major", "minor"):
                raise ProjectError('key must look like "A minor" or "F# major"')
        if "bpm_source" in fields and fields["bpm_source"] != spec.bpm_source:
            hint = fields["bpm_source"] or spec.detected_bpm
            info = S.analyse(self._audio(song_id, spec.file or ""), hint)
            fields["loops"] = info["loops"]
            fields.setdefault(
                "loop_start_s", info["loops"].get(str(fields.get("loop_bars", spec.loop_bars)), 0.0)
            )
        elif "loop_bars" in fields and "loop_start_s" not in fields:
            fields["loop_start_s"] = spec.loops.get(str(fields["loop_bars"]), spec.loop_start_s)
        return self._save(song_id, fields)

    def clear(self, song_id: str) -> Song:
        def change(s: Song) -> None:
            s.brief.sample = type(s.brief.sample)()

        return self.store.update(song_id, change)

    # -- preview ---------------------------------------------------------------------------------
    def _preview_key(self, song: Song) -> str:
        spec = song.brief.sample
        path = self.store.assets_dir(song.id) / (spec.file or "")
        stamp = path.stat().st_mtime_ns if path.exists() else 0
        raw = f"{spec.model_dump_json()}|{stamp}|{song.brief.seed}"
        return hashlib.sha1(raw.encode()).hexdigest()[:10]  # noqa: S324

    def preview_path(self, song_id: str) -> Path:
        song = self.store.load(song_id)
        if not self.active(song):
            raise ProjectError("pick a sample file first")
        spec = song.brief.sample
        try:
            plan = S.make_plan(spec)
            loop = S.render_loop(self._audio(song_id, spec.file or ""), spec, plan)
        except S.SampleError as exc:
            raise ProjectError(str(exc)) from None
        out = self.store.renders_dir(song_id) / f"sample-preview-{self._preview_key(song)}.wav"
        if not out.is_file():
            for old in out.parent.glob("sample-preview-*.wav"):
                old.unlink(missing_ok=True)
            arranged = S.arrange(
                loop, plan, [("verse", plan.bars_per_loop * 2)], spec.flip, song.brief.seed
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            sf.write(str(out), arranged, S.WORK_SR, subtype="PCM_16")
        return out

    # -- making a sample with AI -------------------------------------------------------------------
    def generate(self, song_id: str, description: str, count: int) -> None:
        song = self.store.load(song_id)
        if self.sketch.backend != "acestep-api":
            raise ProjectError("making a sample needs the ACE-Step API; set HHS_ENGINE=acestep-api")
        if not 1 <= count <= 3:
            raise ProjectError("make 1 to 3 samples at a time")
        text, removed = filter_text(description, song.brief.subgenre)
        if not text.strip():
            raise ProjectError(
                "describe the sample, for example: 1970s soul, warm strings, vinyl"
                + (f" (removed: {', '.join(removed)})" if removed else "")
            )
        if self.gen.get(song_id)["pending"] + count > 6:
            raise ProjectError("samples are already being made; wait for them to finish")
        b = song.brief
        genre = SUBGENRE_LABELS.get(b.subgenre, "hip-hop")
        prompt = (
            f"{text}, sample-style loop for a {genre} beat, no drums, no vocals, "
            f"repeating {GEN_BARS // 2}-bar phrase"
        )
        self.store.update(song_id, lambda s: setattr(s.brief.sample, "description", text))
        self.gen.update(song_id, error=None)
        self.gen.add(song_id, count)
        for k in range(count):
            spec = JobSpec(
                JobType.GENERATE,
                prompt=prompt,
                lyrics="[Instrumental]",
                duration_s=round(GEN_BARS * S.bar_s(b.bpm), 2),
                bpm=b.bpm,
                key=key_for(b),
                seed=b.seed + 1000 + k + len(self.renderer.list_assets(song_id)),
                label=f"{song_id}/sample",
            )
            self.sketch.jobs.submit(
                self.sketch.backend,
                spec,
                out_dir=self.store.audio_dir(song_id) / "_tmp",
                before=lambda: self.sketch.manager.ensure(self.sketch.backend),
                on_done=lambda r: self._runner.submit(self._generated, song_id, r),
            )

    def _generated(self, song_id: str, record: Any) -> None:
        try:
            result = record.result
            if result is None or result.status != "ok" or not result.outputs:
                self.gen.update(
                    song_id,
                    error=(result.error if result else None) or "the engine returned no audio",
                )
                return
            src = Path(result.outputs[0])
            folder = self.store.assets_dir(song_id)
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / S.new_asset_name(GEN_PREFIX)
            shutil.move(str(src), str(dest))
            song = self.store.load(song_id)
            if not self.active(song):
                self.select(song_id, dest.name)
        except NotFound:
            pass
        except Exception as exc:  # noqa: BLE001
            log.exception("could not keep the generated sample")
            self.gen.update(song_id, error=f"could not keep the sample: {exc}")
        finally:
            self.gen.add(song_id, -1)

    # -- building around the sample (called by SketchService) --------------------------------------
    def check_build(self, song: Song) -> list[str]:
        problems: list[str] = []
        ok, why = ready(self.settings, self.sketch.backend)
        if not ok:
            problems.append(why)
        try:
            S.make_plan(song.brief.sample)
        except S.SampleError as exc:
            problems.append(f"Sample: {exc}")
        return problems

    def _arranged(self, song: Song, seed: int, extra_bars: int) -> tuple[np.ndarray, S.Plan]:
        spec = song.brief.sample
        plan = S.make_plan(spec)
        loop = S.render_loop(self._audio(song.id, spec.file or ""), spec, plan)
        sections = [(s.kind, s.bars) for s in song.arrangement.sections]
        return S.arrange(loop, plan, sections, spec.flip, seed, extra_bars), plan

    def job_spec(self, song: Song, take: Take, prompt: EnginePrompt) -> JobSpec:
        arranged, _plan = self._arranged(
            song, take.seed, extra_bars=1
        )  # the spare bar grid lock trims
        folder = self.store.audio_dir(song.id) / "_tmp"
        folder.mkdir(parents=True, exist_ok=True)
        src = folder / f"sample-src-{take.id}.wav"
        sf.write(str(src), arranged, S.WORK_SR, subtype="PCM_24")
        self._tmp[take.id] = src
        return JobSpec(
            JobType.COMPLETE,
            prompt=f"{prompt.caption}, {SAMPLE_WORDS}",
            lyrics=prompt.lyrics,
            duration_s=len(arranged) / S.WORK_SR,
            bpm=prompt.bpm,
            key=prompt.key,
            seed=take.seed,
            source_audio=src,
            tracks=("drums", "bass"),
            model="base",
            label=f"{song.id}/{take.id}/complete",
        )

    def release(self, take_id: str) -> None:
        path = self._tmp.pop(take_id, None)
        if path:
            path.unlink(missing_ok=True)

    def lanes(
        self, song_id: str, take: Take, locked: np.ndarray, sr: int, split: Any
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        """Drums + 808 from the completed song, the Sample lane exactly as arranged, Music empty."""
        song = self.store.load(song_id)
        arranged, plan = self._arranged(song, take.seed, extra_bars=0)
        n = len(locked)
        sample = S.resample(arranged, S.WORK_SR, sr)
        sample = sample[:n] if len(sample) >= n else np.pad(sample, ((0, n - len(sample)), (0, 0)))
        lanes = {
            "drums": split.drums,
            "music": np.zeros_like(split.music),
            SAMPLE_LANE: sample.astype("float32"),
        }
        spec = song.brief.sample
        info = {
            "file": spec.file,
            "mode": spec.mode,
            "practice_only": spec.practice_only,
            "flip": spec.flip,
            **plan.to_dict(),
        }
        return lanes, info
