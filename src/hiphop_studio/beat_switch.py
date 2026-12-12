"""Beat switch (R6): a new subgenre, key or tempo from one bar on.

A switch splits the song into two generations, one per beat, joined on the bar line:

  bars 1 .. N-1   kept from the take you start from, sample for sample
  bars N .. end   a new generation for the new beat, grid-locked to its own tempo and split
                  into Drums and Music like any song take

The join is a hard cut on the bar line (the new beat starts on its downbeat) with a few
milliseconds of fade on the old side so nothing clicks. After a tempo change the take carries a
tempo map, which is what keeps every later edit, event and render on the right bar line.
Vocal, sample and instrument lanes are silent after the switch: they were made for the old beat,
so they are made again for the new one in the Vocals tab and the Studio."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from .arrangement import LANES, Arrangement, Section
from .banned import filter_text
from .brief import Brief, Feel, KeyColour, KeyRoot, SampleSpec, Subgenre
from .gridlock import conform, estimate_grid
from .jobs import JobSpec, JobType, bar_seconds
from .keycheck import harmony_check
from .projects import ProjectError, Song, Take
from .prompt import build_prompt, preset_brief
from .queue import JobRecord
from .regions import bar_sample
from .sectionmap import take_arrangement
from .stems import split_drums_music
from .studio import StudioService, _read, _stereo, _to_sr

log = logging.getLogger(__name__)
FADE_OUT_MS = 5.0  # the old beat's last milliseconds before the bar line
FADE_IN_MS = 0.5  # just enough to start from zero without softening the downbeat


class SwitchSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bar: int = Field(ge=2, le=512)  # the first bar of the new beat
    subgenre: Subgenre | None = None
    bpm: int | None = Field(None, ge=60, le=200)
    feel: Feel | None = None
    key_root: KeyRoot | None = None
    key_colour: KeyColour | None = None
    notes: str = Field("", max_length=300)
    takes: int = Field(1, ge=1, le=4)


def switch_brief(base: Brief, spec: SwitchSpec) -> Brief:
    """The Brief for the new beat: the song's own, with another subgenre's groove if one was
    picked, then whatever the user set by hand."""
    data = base.model_dump()
    if spec.subgenre and spec.subgenre != base.subgenre:
        preset = preset_brief(spec.subgenre).model_dump()
        for k in ("subgenre", "bpm", "feel", "swing", "key_colour", "key_root", "backbeat",
                  "hats", "bass808", "instruments", "lead", "loop_bars"):  # fmt: skip
            data[k] = preset[k]
    for k in ("bpm", "feel", "key_root", "key_colour"):
        if getattr(spec, k) is not None:
            data[k] = getattr(spec, k)
    data["notes"] = spec.notes
    data["sample"] = SampleSpec().model_dump()  # the sample belongs to the first beat
    data["vocals"] = {"layers": [], "voice": ""}
    from .harmony import BY_ID

    h = data["harmony"]
    if h["lock"] and h["progression"]:
        mode = "major" if data["key_colour"] == "soulful_major" else "minor"
        if BY_ID[h["progression"]].mode != mode:  # a progression cannot cross modes: drop the lock
            data["harmony"] = {"lock": False, "progression": None}
    return Brief.model_validate(data)


def join_on_bar_line(old: np.ndarray, new: np.ndarray, at: int, sr: int) -> np.ndarray:
    """old[:at] followed by `new`, both (samples, channels). The old side fades out over its
    last FADE_OUT_MS and the new side fades in over FADE_IN_MS: a cut, not a crossfade."""
    head = old[:at].copy()
    tail = new.copy()
    k = min(len(head), max(1, int(sr * FADE_OUT_MS / 1000)))
    if k:
        head[-k:] *= np.linspace(1.0, 0.0, k, dtype="float32")[:, None]
    m = min(len(tail), max(1, int(sr * FADE_IN_MS / 1000)))
    if m:
        tail[:m] *= np.linspace(0.0, 1.0, m, endpoint=False, dtype="float32")[:, None]
    return np.concatenate([head, tail])


class BeatSwitchService:
    def __init__(self, studio: StudioService) -> None:
        self.studio = studio
        self.base = studio.base
        self.store = studio.store

    def describe(self, brief_b: Brief, key: str, bpm: int) -> dict[str, Any]:
        return {
            "subgenre": brief_b.subgenre, "bpm": bpm, "key": key, "feel": brief_b.feel,
        }  # fmt: skip

    def switch(self, song_id: str, take_id: str, spec: SwitchSpec) -> Song:
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars and parent.bpm
        if not 2 <= spec.bar <= parent.bars:
            raise ProjectError(f"the switch bar must be 2 to {parent.bars}")
        if not any((spec.subgenre, spec.bpm, spec.feel, spec.key_root, spec.key_colour)):
            raise ProjectError("pick a new subgenre, tempo or key for the second beat")
        try:
            brief_b = switch_brief(song.brief, spec)
        except ValueError as exc:
            raise ProjectError(str(exc)) from None
        text, removed = filter_text(spec.notes, brief_b.subgenre) if spec.notes else ("", [])
        brief_b = brief_b.model_copy(update={"notes": text})
        bars_b = parent.bars - spec.bar + 1
        remaining = _sections_from(take_arrangement(song, parent), spec.bar)
        prompt = build_prompt(brief_b, Arrangement(sections=remaining))
        tempo = parent.tempo.with_switch(spec.bar, brief_b.bpm)
        tempo_map = None if tempo.uniform_bpm is not None else tempo.to_list()
        edit = {
            "kind": "beat_switch", "preset": "beat_switch_new", "label": "Beat switch",
            "start_bar": spec.bar, "end_bar": parent.bars, "lanes": list(LANES),
            "prompt": prompt.caption, "removed": removed,
            "switch": self.describe(brief_b, prompt.key, brief_b.bpm),
        }  # fmt: skip
        updated, created = self.studio._new_takes(
            song_id, parent, spec.takes, edit, "queued", extra={"tempo_map": tempo_map}
        )
        for take in created:
            job = JobSpec(
                JobType.GENERATE,
                prompt=prompt.caption,
                lyrics=prompt.lyrics,
                # one bar more than needed, so grid lock trims instead of pads
                duration_s=prompt.duration_s + bar_seconds(prompt.bpm),
                bpm=prompt.bpm,
                key=prompt.key,
                seed=take.seed,
                label=f"{song_id}/{take.id}",
            )
            self.base.jobs.submit(
                self.base.backend,
                job,
                out_dir=self.store.audio_dir(song_id) / "_tmp",
                before=lambda: self.base.manager.ensure(self.base.backend),
                on_start=lambda _r, t=take: self.base._mark(song_id, t.id, status="running"),
                on_done=lambda r, t=take: self._finish(
                    song_id, parent, t, spec.bar, bars_b, prompt.bpm, prompt.key, r
                ),
            )
        return updated

    def _finish(
        self,
        song_id: str,
        parent: Take,
        take: Take,
        bar: int,
        bars_b: int,
        bpm_b: int,
        key_b: str,
        record: JobRecord,
    ) -> None:
        result = record.result
        assert result is not None
        if result.status != "ok" or not result.outputs:
            self.base._mark(
                song_id, take.id, status="failed", seconds=result.seconds,
                error=result.error or "the engine returned no audio",
            )  # fmt: skip
            return
        raw = self.store.audio_dir(song_id) / f"take-{take.id}-raw{Path(result.outputs[0]).suffix}"
        try:
            raw.parent.mkdir(parents=True, exist_ok=True)
            Path(result.outputs[0]).replace(raw)
        except OSError as exc:
            self.base._mark(song_id, take.id, status="failed", error=f"could not save audio: {exc}")
            return
        self.base._mark(song_id, take.id, status="processing", seconds=result.seconds)
        self.base._post.submit(
            self._postprocess, song_id, parent, take, bar, bars_b, bpm_b, key_b, raw, result
        )

    def _postprocess(
        self,
        song_id: str,
        parent: Take,
        take: Take,
        bar: int,
        bars_b: int,
        bpm_b: int,
        key_b: str,
        raw: Path,
        result: Any,
    ) -> None:
        try:
            old, sr = self.studio._lane_audio(song_id, parent)
            n_old = len(old["drums"])
            at = bar_sample(bar, n_old, parent.tempo)

            audio, asr = _read(raw)
            audio = _to_sr(_stereo(audio), asr, sr)
            info = estimate_grid(audio.mean(axis=1), sr, bpm_b)
            new = conform(audio, sr, info, bars_b)
            split = split_drums_music(new, sr)
            new_parts = {"drums": split.drums, "music": split.music}
            out: dict[str, np.ndarray] = {}
            for name, data in old.items():
                tail = new_parts.get(name)
                if tail is None:  # vocals, sample and instrument lanes: silence on the new beat
                    tail = np.zeros((len(new), data.shape[1]), dtype="float32")
                out[name] = join_on_bar_line(data, tail[:, : data.shape[1]], at, sr)
            analysis: dict[str, Any] = {
                "notes": list(result.notes),
                "grid_b": info.to_dict(),
                "split_b": split.to_dict(),
                "join_sample": at,
            }
            try:
                analysis["key_check_b"] = harmony_check(
                    new_parts["music"].mean(axis=1), sr, key_b, "music"
                )
            except Exception as exc:  # noqa: BLE001 - advisory
                log.warning("harmony check of the new beat failed: %s", exc)
            self.studio._save(song_id, take, out, sr, {"edit": {}, **analysis})
            raw.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001
            log.exception("beat switch failed for take %s", take.id)
            self.base._mark(song_id, take.id, status="failed", error=f"beat switch failed: {exc}")


def _sections_from(arrangement: Arrangement, bar: int) -> list[Section]:
    """The sections from `bar` to the end; a section the switch cuts into keeps its later bars."""
    out: list[Section] = []
    for sec, first, last in arrangement.section_ranges():
        if last < bar:
            continue
        out.append(Section(kind=sec.kind, bars=last - max(first, bar) + 1))
    return out
