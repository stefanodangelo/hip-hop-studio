"""Generation: a brief becomes 1 to 4 takes, produced one at a time on the job queue.

A sketch take is a 16-bar loop sketch (R1). A song take (R2) is the whole arrangement in one
generation, followed by CPU post-processing: grid lock to exact bars, then the split into the
Drums + 808 and Music lanes that events are applied to."""

from __future__ import annotations

import logging
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .engine_manager import EngineManager
from .features import unsupported
from .gridlock import conform, estimate_grid
from .jobs import JobSpec, JobType
from .keycheck import harmony_check
from .projects import NotFound, ProjectError, ProjectStore, Song, Take
from .prompt import EnginePrompt, bar_seconds, build_prompt
from .queue import JobQueue, JobRecord
from .render import write_flac
from .stems import split_drums_music

log = logging.getLogger(__name__)
MAX_PENDING = 8
BUSY = ("queued", "running", "processing")


class SketchService:
    def __init__(
        self, store: ProjectStore, jobs: JobQueue, manager: EngineManager, backend: str
    ) -> None:
        self.store = store
        self.jobs = jobs
        self.manager = manager
        self.backend = backend
        self._post = ThreadPoolExecutor(max_workers=1, thread_name_prefix="post")
        self._lock = threading.Lock()
        self.sample: Any = None  # the SampleService, set by it when the app starts
        self.draft: Any = None  # the DraftService (MiniMax drafts), set by it when the app starts

    def close(self) -> None:
        self._post.shutdown(wait=False, cancel_futures=True)

    # -- making takes ----------------------------------------------------------------------------
    def generate(self, song_id: str, count: int | None = None, kind: str = "sketch") -> Song:
        song = self.store.load(song_id)
        problems = unsupported(song.brief)
        if kind == "song":
            if not song.arrangement.sections:
                problems.append("Add at least one section on the Arrangement screen first.")
            problems += song.arrangement.problems()
        if self.sample and self.sample.active(song):
            if kind == "song":
                problems += self.sample.check_build(song)
            else:
                problems.append(
                    "Sample mode builds songs: use Make song on the Arrangement tab, "
                    "or clear the sample on the Sample tab"
                )
        if kind == "song" and self.draft and self.draft.active(song):
            problems += self.draft.check(song)
        if problems:
            raise ProjectError("; ".join(problems))
        pending = sum(t.status in BUSY for t in song.takes)
        count = count or song.brief.takes
        if not 1 <= count <= 4:
            raise ProjectError("takes per run must be 1 to 4")
        if pending + count > MAX_PENDING:
            raise ProjectError(f"{pending} takes are already waiting; wait for them to finish")
        arrangement = song.arrangement if kind == "song" else None
        prompt = build_prompt(song.brief, arrangement)
        drafting = bool(kind == "song" and self.draft and self.draft.active(song))
        created: list[Take] = []

        def add(s: Song) -> None:
            for _ in range(count):
                number = s.next_take_number
                s.next_take_number += 1
                take = Take(
                    id=f"t{number:08x}",
                    number=number,
                    seed=s.brief.seed + number - 1,
                    engine=self.draft.engine if drafting else self.backend,
                    caption=prompt.caption,
                    key=prompt.key,
                    bpm=prompt.bpm,
                    kind=kind,  # type: ignore[arg-type]
                )
                if arrangement:
                    take.bars = arrangement.total_bars
                    take.structure = [
                        {"kind": sec.kind, "bars": sec.bars} for sec in arrangement.sections
                    ]
                    take.sections = [
                        {"id": sec.id, "kind": sec.kind, "bars": sec.bars, "name": sec.name}
                        for sec in arrangement.sections
                    ]
                s.takes.append(take)
                created.append(take)

        updated = self.store.update(song_id, add)
        for take in created:
            self._submit(song_id, take, prompt)
        return updated

    def generate_song(self, song_id: str, count: int | None = None) -> Song:
        return self.generate(song_id, count, kind="song")

    def _submit(self, song_id: str, take: Take, prompt: EnginePrompt) -> None:
        song = self.store.load(song_id)
        if take.kind == "song" and self.sample and self.sample.active(song):
            try:
                spec = self.sample.job_spec(song, take, prompt)
            except Exception as exc:  # noqa: BLE001
                self._mark(song_id, take.id, status="failed", error=f"sample: {exc}")
                return
        elif self.draft and take.engine == self.draft.engine:
            spec = self.draft.job_spec(song, take, prompt)
        else:
            spec = self._generate_spec(song_id, take, prompt)
        tmp = self.store.audio_dir(song_id) / "_tmp"
        remote = bool(self.draft and take.engine == self.draft.engine)  # MiniMax runs in the cloud
        self.jobs.submit(
            take.engine if remote and take.engine else self.backend,
            spec,
            out_dir=tmp,
            before=(lambda: None) if remote else (lambda: self.manager.ensure(self.backend)),
            on_start=lambda _r: self._mark(song_id, take.id, status="running"),
            on_done=lambda r: self._finish(song_id, take, prompt, r),
        )

    def _generate_spec(self, song_id: str, take: Take, prompt: EnginePrompt) -> JobSpec:
        return JobSpec(
            JobType.GENERATE,
            prompt=prompt.caption,
            lyrics=prompt.lyrics,
            # a song take is asked for one bar more, so grid lock can trim instead of pad
            duration_s=prompt.duration_s + (bar_seconds(prompt.bpm) if take.kind == "song" else 0),
            bpm=prompt.bpm,
            key=prompt.key,
            seed=take.seed,
            label=f"{song_id}/{take.id}",
        )

    def _mark(self, song_id: str, take_id: str, **fields: object) -> None:
        def change(s: Song) -> None:
            try:
                t = s.take(take_id)
            except NotFound:
                return  # the take was deleted while it waited
            for k, v in fields.items():
                setattr(t, k, v)

        try:
            self.store.update(song_id, change)
        except NotFound:
            pass

    def _finish(self, song_id: str, take: Take, prompt: EnginePrompt, record: JobRecord) -> None:
        result = record.result
        assert result is not None
        if self.sample:
            self.sample.release(take.id)
        if result.status != "ok" or not result.outputs:
            self._mark(
                song_id, take.id, status="failed", seconds=result.seconds,
                error=result.error or "the engine returned no audio",
            )  # fmt: skip
            return
        src = Path(result.outputs[0])
        analysis: dict[str, object] = {"notes": list(result.notes), "audio": result.audio}
        if take.kind == "song":
            raw = self.store.audio_dir(song_id) / f"take-{take.id}-raw{src.suffix}"
            try:
                raw.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(raw))
            except OSError as exc:
                self._mark(song_id, take.id, status="failed", error=f"could not save audio: {exc}")
                return
            self._mark(song_id, take.id, status="processing", seconds=result.seconds)
            self._post.submit(self._postprocess, song_id, take, prompt, raw, analysis)
            return
        dest = self.store.audio_dir(song_id) / f"take-{take.id}{src.suffix}"
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        except OSError as exc:
            self._mark(song_id, take.id, status="failed", error=f"could not save audio: {exc}")
            return
        self._key_check(analysis, dest, prompt)
        self._mark(
            song_id,
            take.id,
            status="ok",
            file=f"audio/{dest.name}",
            seconds=result.seconds,
            duration_s=(result.audio or {}).get("duration_s"),
            analysis=analysis,
        )

    @staticmethod
    def _key_check(analysis: dict[str, object], path: Path, prompt: EnginePrompt) -> None:
        """Harmony Check on a whole file: sketches have no lanes, so the mix is all there is."""
        try:
            data, sr = sf.read(str(path), dtype="float32", always_2d=True)
            analysis["key_check"] = harmony_check(data.mean(axis=1), sr, prompt.key, "mix")
        except Exception as exc:  # noqa: BLE001 - the check is advisory
            log.warning("key check failed for %s: %s", path, exc)

    @staticmethod
    def _harmony_check(
        analysis: dict[str, object], music: np.ndarray, sr: int, prompt: EnginePrompt, lane: str
    ) -> None:
        """Harmony Check on the harmonic lanes only: minor against its relative major."""
        try:
            analysis["key_check"] = harmony_check(music.mean(axis=1), sr, prompt.key, lane)
        except Exception as exc:  # noqa: BLE001 - the check is advisory
            log.warning("harmony check failed: %s", exc)

    # -- song takes: grid lock and lane split ------------------------------------------------------
    def _postprocess(
        self, song_id: str, take: Take, prompt: EnginePrompt, raw: Path, analysis: dict[str, object]
    ) -> None:
        try:
            assert take.bars is not None
            audio, sr = sf.read(str(raw), dtype="float32", always_2d=True)
            info = estimate_grid(audio.mean(axis=1), sr, prompt.bpm)
            locked = conform(audio, sr, info, take.bars)
            audio_dir = self.store.audio_dir(song_id)
            mix_path = audio_dir / f"take-{take.id}.flac"
            write_flac(mix_path, locked, sr)
            song = self.store.load(song_id)
            if self.draft and take.engine == self.draft.engine:
                raw_s = len(audio) / sr
                analysis["draft_notes"] = self.draft.notes(
                    raw_s, info.est_bpm, take.bars, prompt.bpm
                )
                self._mark(song_id, take.id, status="processing")  # the split can take a while
                parts, split_dict = self.draft.lanes(song_id, take, locked, sr, song)
                locked = np.clip(sum(parts.values()), -1.0, 1.0).astype("float32")
                write_flac(mix_path, locked, sr)
            else:
                split = split_drums_music(locked, sr)
                parts = {"drums": split.drums, "music": split.music}
                split_dict = split.to_dict()
            if self.sample and self.sample.active(song):
                parts, sample_info = self.sample.lanes(song_id, take, locked, sr, split)
                analysis["sample"] = sample_info
                locked = np.clip(sum(parts.values()), -1.0, 1.0).astype("float32")
                write_flac(mix_path, locked, sr)
            lanes = {}
            for name, data in parts.items():
                path = audio_dir / f"take-{take.id}-{name}.flac"
                write_flac(path, data, sr)
                lanes[name] = f"audio/{path.name}"
            raw.unlink(missing_ok=True)
            analysis["grid_notes"] = list(info.notes)
            harmonic = sum(parts[k] for k in parts if k in ("music", "sample"))
            self._harmony_check(analysis, harmonic, sr, prompt, "music")
            self._mark(
                song_id,
                take.id,
                status="ok",
                file=f"audio/{mix_path.name}",
                duration_s=len(locked) / sr,
                analysis=analysis,
                grid=info.to_dict(),
                split=split_dict,
                lanes=lanes,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("post-processing failed for take %s", take.id)
            self._mark(song_id, take.id, status="failed", error=f"post-processing failed: {exc}")

    # -- housekeeping ------------------------------------------------------------------------------
    def delete_take(self, song_id: str, take_id: str) -> Song:
        removed: list[str] = []

        def change(s: Song) -> None:
            t = s.take(take_id)
            if t.status in BUSY:
                raise ProjectError("this take is still being made")
            if t.file:
                removed.append(t.file)
            removed.extend((t.lanes or {}).values())
            for child in s.takes:  # edits made from this take now hang off its parent
                if child.parent == take_id:
                    child.parent = t.parent
            s.takes = [x for x in s.takes if x.id != take_id]

        song = self.store.update(song_id, change)
        for rel in removed:
            self.store.resolve_file(song_id, rel).unlink(missing_ok=True)
        for render in self.store.renders_dir(song_id).glob(f"{take_id}-*"):
            render.unlink(missing_ok=True)
        return song
