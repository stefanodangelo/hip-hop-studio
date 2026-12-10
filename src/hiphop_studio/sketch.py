"""R1 generation: a brief becomes 1 to 4 takes, produced one at a time on the job queue."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from .engine_manager import EngineManager
from .features import unsupported
from .jobs import JobSpec, JobType
from .keycheck import compare_to_brief, estimate_key
from .projects import NotFound, ProjectError, ProjectStore, Song, Take
from .prompt import EnginePrompt, build_prompt
from .queue import JobQueue, JobRecord

log = logging.getLogger(__name__)
MAX_PENDING = 8


class SketchService:
    def __init__(
        self, store: ProjectStore, jobs: JobQueue, manager: EngineManager, backend: str
    ) -> None:
        self.store = store
        self.jobs = jobs
        self.manager = manager
        self.backend = backend

    def generate(self, song_id: str, count: int | None = None) -> Song:
        song = self.store.load(song_id)
        problems = unsupported(song.brief)
        if problems:
            raise ProjectError(" ".join(problems))
        pending = sum(t.status in ("queued", "running") for t in song.takes)
        count = count or song.brief.takes
        if not 1 <= count <= 4:
            raise ProjectError("takes per run must be 1 to 4")
        if pending + count > MAX_PENDING:
            raise ProjectError(f"{pending} takes are already waiting; wait for them to finish")
        prompt = build_prompt(song.brief)
        created: list[Take] = []

        def add(s: Song) -> None:
            for _ in range(count):
                number = s.next_take_number
                s.next_take_number += 1
                take = Take(
                    id=f"t{number:08x}",
                    number=number,
                    seed=s.brief.seed + number - 1,
                    engine=self.backend,
                    caption=prompt.caption,
                    key=prompt.key,
                    bpm=prompt.bpm,
                )
                s.takes.append(take)
                created.append(take)

        updated = self.store.update(song_id, add)
        for take in created:
            self._submit(song_id, take, prompt)
        return updated

    def _submit(self, song_id: str, take: Take, prompt: EnginePrompt) -> None:
        spec = JobSpec(
            JobType.GENERATE,
            prompt=prompt.caption,
            lyrics=prompt.lyrics,
            duration_s=prompt.duration_s,
            bpm=prompt.bpm,
            key=prompt.key,
            seed=take.seed,
            label=f"{song_id}/{take.id}",
        )
        tmp = self.store.audio_dir(song_id) / "_tmp"
        self.jobs.submit(
            self.backend,
            spec,
            out_dir=tmp,
            before=lambda: self.manager.ensure(self.backend),
            on_start=lambda _r: self._mark(song_id, take.id, status="running"),
            on_done=lambda r: self._finish(song_id, take, prompt, r),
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
        if result.status != "ok" or not result.outputs:
            self._mark(
                song_id, take.id, status="failed", seconds=result.seconds,
                error=result.error or "the engine returned no audio",
            )  # fmt: skip
            return
        src = Path(result.outputs[0])
        dest = self.store.audio_dir(song_id) / f"take-{take.id}{src.suffix}"
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        except OSError as exc:
            self._mark(song_id, take.id, status="failed", error=f"could not save audio: {exc}")
            return
        analysis: dict[str, object] = {"notes": list(result.notes), "audio": result.audio}
        try:
            analysis["key_check"] = compare_to_brief(estimate_key(dest), prompt.key)
        except Exception as exc:  # noqa: BLE001 - the check is advisory
            log.warning("key check failed for %s: %s", dest, exc)
        self._mark(
            song_id,
            take.id,
            status="ok",
            file=f"audio/{dest.name}",
            seconds=result.seconds,
            duration_s=(result.audio or {}).get("duration_s"),
            analysis=analysis,
        )

    def delete_take(self, song_id: str, take_id: str) -> Song:
        removed: list[str] = []

        def change(s: Song) -> None:
            t = s.take(take_id)
            if t.status in ("queued", "running"):
                raise ProjectError("this take is still being made")
            if t.file:
                removed.append(t.file)
            s.takes = [x for x in s.takes if x.id != take_id]

        song = self.store.update(song_id, change)
        for rel in removed:
            self.store.resolve_file(song_id, rel).unlink(missing_ok=True)
        return song
