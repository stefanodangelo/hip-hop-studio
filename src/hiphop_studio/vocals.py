"""Vocals (R4): lead, ad-libs and vocalisms, made over the beat one layer and one section at a time.

A vocal run is a new take that is a copy of its parent with vocal lanes filled in. Layers are made
in order so each one hears the ones before it: the lead hears the beat, the ad-libs hear the beat
and the lead, the vocalisms hear all of those. A section is a job of its own, with one bar of
context on each side, and is taken back on the bar lines, so any one part can be redone without
touching the rest. One voice description and one seed family are used for every job in a song."""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .arrangement import (
    INSTRUMENT_PREFIX,
    LANE_LABELS,
    VOCAL_LANES,
    Arrangement,
    Section,
    lane_label,
)
from .banned import filter_text
from .config import Settings
from .draft import FIT_WARN_PCT, _fit_length, _to_stereo, fit_vocal
from .jobs import JobResult, JobSpec, JobType
from .phrases import (
    ADLIB_DELIVERY,
    ADLIB_DENSITY,
    DEFAULT_VOICE,
    INSTRUMENTS,
    LEAD_DELIVERY,
    LYRIC_TAG,
    SECTION_LABELS,
    VOCALISM_DELIVERY,
    VOCALISM_KIND,
    VOICE_PRESETS,
    instrument_track,
)
from .projects import ProjectError, Song, Take
from .regions import (
    Region,
    bar_sample,
    measure_shift,
    rms,
    shift_audio,
    splice,
    window_for,
)
from .sectionmap import take_arrangement
from .songrender import read_audio_any, safe_asset_name, to_stereo
from .studio import StudioService, _read, _stereo, _to_sr

log = logging.getLogger(__name__)

LAYERS = ("lead", "adlibs", "vocalisms")
MAX_VOCAL_BARS = 32  # one job covers at most this many bars
TARGET_RMS_DB = {"lead": -20.0, "adlibs": -24.0, "vocalisms": -26.0}
MAX_LEVEL_DB = 20.0
BLEED_MATCH = 0.6  # a vocal stem this similar to the beat in timing probably contains the beat
DEFAULT_CUES = ("yeah", "uh", "skrrt", "let's go")
LAYER_LABEL = {"lead": "Lead", "adlibs": "Ad-libs", "vocalisms": "Vocalisms"}


@dataclass
class Step:
    layer: str
    section: Section
    start: int  # first and last bar of the section, 1-based
    end: int
    detail: str  # the layer's delivery words, added to the caption
    lyrics: str
    copy_from: tuple[int, int] | None = None  # copy this bar range instead of making audio
    lane: str = ""  # the lane it fills; the layer's own lane when empty
    track: str = ""  # ACE-Step track class; chosen from the layer when empty
    target_db: float | None = None  # RMS level to match; the layer's default when empty

    @property
    def target(self) -> str:
        return self.lane or self.layer

    @property
    def label(self) -> str:
        if self.layer == "instrument":
            return f"{lane_label(self.lane)}, bars {self.start}–{self.end}"
        sec = SECTION_LABELS[self.section.kind]
        return f"{LAYER_LABEL[self.layer]}, {sec} bars {self.start}–{self.end}"


@dataclass
class Overrides:
    """What a Studio preset changes for one layer, whatever the section's plan says."""

    density: str | None = None
    delivery: str | None = None
    kind: str | None = None


@dataclass
class StepOutcome:
    step: Step
    ok: bool
    error: str | None = None
    notes: list[str] = field(default_factory=list)


def ready(settings: Settings, backend: str) -> tuple[bool, str]:
    if backend != "acestep-api":
        return False, "vocals run through the ACE-Step API; set HHS_ENGINE=acestep-api"
    if not settings.acestep_base_model:
        return False, "vocals need the ACE-Step base model; set HHS_ACESTEP_BASE_MODEL"
    return True, ""


def voice_phrase(voice: str, subgenre: str) -> tuple[str, list[str]]:
    """The one voice description used by every vocal job in the song."""
    v = voice.strip()
    if not v:
        return VOICE_PRESETS[DEFAULT_VOICE][1], []
    if v in VOICE_PRESETS:
        return VOICE_PRESETS[v][1], []
    return filter_text(v, subgenre)


def _lyrics_for(layer: str, section: Section, bars: int, detail: dict[str, Any]) -> str:
    tag = f"[{LYRIC_TAG[section.kind]}]"
    if layer == "lead":
        return f"{tag}\n{section.vocals.lead.lyrics.strip()}"
    if layer == "adlibs":
        cues = [c.strip() for c in re.split(r"[,\n]", detail["cue"]) if c.strip()] or list(
            DEFAULT_CUES
        )
        n = max(2, bars // 4) if detail["density"] == "sparse" else max(4, bars)
        return tag + "\n" + "\n".join(f"({cues[i % len(cues)]})" for i in range(n))
    text = VOCALISM_KIND[detail["kind"]][2]
    return tag + "\n" + "\n".join(text for _ in range(max(2, bars // 2)))


def _detail(layer: str, section: Section, ov: Overrides | None) -> dict[str, Any]:
    v = section.vocals
    ov = ov or Overrides()
    if layer == "lead":
        return {"delivery": ov.delivery or v.lead.delivery}
    if layer == "adlibs":
        return {
            "cue": v.adlibs.cue,
            "density": ov.density or v.adlibs.density,
            "delivery": ov.delivery or v.adlibs.delivery,
        }
    return {"kind": ov.kind or v.vocalisms.kind, "delivery": ov.delivery or v.vocalisms.delivery}


def _words(layer: str, d: dict[str, Any]) -> str:
    if layer == "lead":
        return LEAD_DELIVERY[d["delivery"]][1]
    if layer == "adlibs":
        return f"{ADLIB_DENSITY[d['density']][1]}, {ADLIB_DELIVERY[d['delivery']][1]}"
    return f"{VOCALISM_KIND[d['kind']][1]}, {VOCALISM_DELIVERY[d['delivery']][1]}"


def plan_steps(
    arrangement: Arrangement,
    layers: list[str],
    only: str | None = None,
    region: Region | None = None,
    overrides: Overrides | None = None,
) -> list[Step]:
    """The jobs for a run, in the order they must be made. Raises ProjectError with what is missing.

    Without a region this follows the sections' vocal plan. With a region (a Studio edit) every
    section it touches is redone for the one layer, whether or not the plan has it switched on."""
    use = [x for x in LAYERS if x in layers and (only is None or x == only)]
    if not use:
        raise ProjectError("turn on that vocal layer in the Brief first")
    ranges = arrangement.section_ranges()
    steps: list[Step] = []
    problems: list[str] = []
    for layer in use:
        for sec, first, last in ranges:
            plan = getattr(sec.vocals, layer)
            if region is None:
                if not plan.on:
                    continue
            elif last < region.start or first > region.end:
                continue
            where = f"{SECTION_LABELS[sec.kind]} (bars {first}–{last})"
            if last - first + 1 > MAX_VOCAL_BARS:
                problems.append(f"{where} is over {MAX_VOCAL_BARS} bars; split it into sections")
                continue
            d = _detail(layer, sec, overrides if region is not None else None)
            if layer == "lead" and not sec.vocals.lead.lyrics.strip():
                problems.append(f"{where}: write the lead lyrics or switch the lead off")
                continue
            copy = None
            if region is None and plan.same_as:
                src = next(((s, a, b) for s, a, b in ranges if s.id == plan.same_as), None)
                if src is None or src[1] >= first or src[2] - src[1] != last - first:
                    problems.append(
                        f"{where}: 'same as' must be an earlier section of equal length"
                    )
                    continue
                if not getattr(src[0].vocals, layer).on:
                    problems.append(f"{where}: the section it copies has this layer switched off")
                    continue
                copy = (src[1], src[2])
            steps.append(
                Step(
                    layer,
                    sec,
                    first,
                    last,
                    _words(layer, d),
                    _lyrics_for(layer, sec, last - first + 1, d),
                    copy,
                )
            )
    if problems:
        raise ProjectError("; ".join(problems))
    if not steps:
        raise ProjectError("no section has a vocal layer switched on; set the vocal plan first")
    return steps


def with_lyrics(
    arrangement: Arrangement, lyrics: dict[str, str]
) -> tuple[Arrangement, dict[str, str]]:
    """The arrangement with the lead written from the Studio's lyrics, one text per section id.

    A section with text gets the lead on, one without gets it off: the lyrics decide where the
    lead sings. A "same as" from the plan is kept only where the text still matches the section
    it copies, so a repeated hook stays an exact copy and a rewritten one is sung anew. Returns the
    arrangement and the lyrics as they were used, which the new takes keep."""
    ids = {s.id for s in arrangement.sections}
    unknown = [k for k in lyrics if k not in ids]
    if unknown:
        raise ProjectError(
            "the lyrics are for sections this version does not have; reload the Studio"
        )
    used = {s.id: lyrics.get(s.id, "").strip() for s in arrangement.sections}
    for s in arrangement.sections:
        if len(used[s.id]) > 2000:
            raise ProjectError(f"the {SECTION_LABELS[s.kind]} lyrics are over 2000 characters")
    if not any(used.values()):
        raise ProjectError("write lyrics in at least one section")
    sections = []
    for s in arrangement.sections:
        text = used[s.id]
        same = s.vocals.lead.same_as
        if same is not None and (not text or used.get(same) != text):
            same = None
        lead = s.vocals.lead.model_copy(update={"on": bool(text), "lyrics": text, "same_as": same})
        vocals = s.vocals.model_copy(update={"lead": lead})
        sections.append(s.model_copy(update={"vocals": vocals}))
    return arrangement.model_copy(update={"sections": sections}), {
        k: v for k, v in used.items() if v
    }


class VocalService:
    def __init__(self, studio: StudioService, settings: Settings) -> None:
        self.studio = studio
        self.base = studio.base
        self.store = studio.store
        self.settings = settings
        self._runner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vocals")

    def close(self) -> None:
        self._runner.shutdown(wait=False, cancel_futures=True)

    # -- entry points ----------------------------------------------------------------------------
    def run(
        self,
        song_id: str,
        take_id: str,
        layer: str | None,
        label: str,
        start_bar: int | None,
        end_bar: int | None,
        overrides: Overrides | None,
        count: int,
        lyrics: dict[str, str] | None = None,
    ) -> Song:
        """Make vocals over a take. With `lyrics` (section id to text, from the Studio) the lead
        sings those words wherever a section has some; the other layers follow the plan."""
        ok, why = ready(self.settings, self.base.backend)
        if not ok:
            raise ProjectError(why)
        if not 1 <= count <= 4:
            raise ProjectError("versions must be 1 to 4")
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars
        layers = list(song.brief.vocals.layers)
        region = None
        if start_bar is not None and end_bar is not None:
            region = Region(start_bar, end_bar)
            try:
                region.check(parent.bars)
            except ValueError as exc:
                raise ProjectError(str(exc)) from None
        if region is not None and layer is None:
            raise ProjectError("pick which vocal layer to redo")
        arrangement = take_arrangement(song, parent)
        extra: dict[str, Any] = {
            # new vocals are meant to be heard, even over a version with the vocals switched off
            "muted": [x for x in parent.muted if x not in VOCAL_LANES],
        }
        if lyrics is not None:
            if layer is not None or region is not None:
                raise ProjectError("lyrics make the whole vocal run, not one layer or region")
            arrangement, extra["lyrics"] = with_lyrics(arrangement, lyrics)
            if "lead" not in layers:
                layers.insert(0, "lead")
        steps = plan_steps(arrangement, layers, layer, region, overrides)
        voice, removed = voice_phrase(song.brief.vocals.voice, song.brief.subgenre)
        edit = {
            "kind": "vocal", "preset": "vocals_run" if layer is None else f"vocal_{layer}",
            "label": label, "start_bar": min(s.start for s in steps),
            "end_bar": max(s.end for s in steps),
            "lanes": sorted({s.layer for s in steps}, key=LAYERS.index),
            "prompt": voice, "removed": removed, "steps_total": len(steps), "steps_done": 0,
            "failed": [],
        }  # fmt: skip
        updated, created = self.studio._new_takes(song_id, parent, count, edit, "queued", extra)
        for k, take in enumerate(created):
            self._runner.submit(
                self._run_take, song_id, parent, take, steps, voice, k, lyrics is not None
            )
        return updated

    def clear(self, song_id: str, take_id: str, layer: str, start_bar: int, end_bar: int) -> Song:
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars
        if layer not in VOCAL_LANES or layer not in (parent.lanes or {}):
            raise ProjectError(f"this take has no {LANE_LABELS.get(layer, layer)} to clear")
        region = Region(start_bar, end_bar)
        try:
            region.check(parent.bars)
        except ValueError as exc:
            raise ProjectError(str(exc)) from None
        edit = {
            "kind": "clear", "preset": "clear_vocals", "label": f"Clear {LANE_LABELS[layer]}",
            "start_bar": start_bar, "end_bar": end_bar, "lanes": [layer], "prompt": "", "removed": [],
        }  # fmt: skip
        updated, [take] = self.studio._new_takes(song_id, parent, 1, edit, "processing")
        try:
            lanes, sr = self.studio._lane_audio(song_id, parent)
            n = len(lanes["drums"])
            s, e = bar_sample(start_bar, n, parent.tempo), bar_sample(end_bar + 1, n, parent.tempo)
            silence = np.zeros_like(lanes[layer])
            lanes[layer] = splice(lanes[layer], silence, 0, s, e, sr)
            self.studio._save(song_id, take, lanes, sr, {"edit": {}, "notes": []})
        except Exception as exc:  # noqa: BLE001
            self.base._mark(song_id, take.id, status="failed", error=f"clear failed: {exc}")
            raise ProjectError(f"clear failed: {exc}") from None
        return self.store.load(song_id)

    def move(
        self,
        song_id: str,
        take_id: str,
        from_layer: str,
        to_layer: str,
        start_bar: int,
        end_bar: int,
    ) -> Song:
        """Move what one vocal lane holds in some bars to another vocal lane, no AI. This is how
        backing from a MiniMax draft goes from Ad-libs to Vocalisms bar by bar."""
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars
        for layer in (from_layer, to_layer):
            if layer not in VOCAL_LANES:
                raise ProjectError("vocals move between Lead, Ad-libs and Vocalisms")
        if from_layer == to_layer:
            raise ProjectError("pick two different vocal lanes")
        if from_layer not in (parent.lanes or {}):
            raise ProjectError(f"this take has no {LANE_LABELS[from_layer]} to move")
        region = Region(start_bar, end_bar)
        try:
            region.check(parent.bars)
        except ValueError as exc:
            raise ProjectError(str(exc)) from None
        edit = {
            "kind": "move", "preset": "move_vocals",
            "label": f"Move {LANE_LABELS[from_layer]} to {LANE_LABELS[to_layer]}",
            "start_bar": start_bar, "end_bar": end_bar, "lanes": [from_layer, to_layer],
            "prompt": "", "removed": [],
        }  # fmt: skip
        updated, [take] = self.studio._new_takes(song_id, parent, 1, edit, "processing")
        try:
            lanes, sr = self.studio._lane_audio(song_id, parent)
            n = len(lanes["drums"])
            s, e = bar_sample(start_bar, n, parent.tempo), bar_sample(end_bar + 1, n, parent.tempo)
            src = lanes[from_layer]
            dst = lanes.get(to_layer, np.zeros_like(src)).copy()
            piece = src[s:e].copy()
            k = min(len(piece) // 2, max(1, int(sr * 0.012)))  # 12 ms edges, so no clicks
            piece[:k] *= np.linspace(0.0, 1.0, k, dtype="float32")[:, None]
            piece[-k:] *= np.linspace(1.0, 0.0, k, dtype="float32")[:, None]
            dst[s:e] += piece
            lanes[to_layer] = dst
            lanes[from_layer] = splice(src, np.zeros_like(src), 0, s, e, sr)
            self.studio._save(song_id, take, lanes, sr, {"edit": {}, "notes": []})
        except Exception as exc:  # noqa: BLE001
            self.base._mark(song_id, take.id, status="failed", error=f"move failed: {exc}")
            raise ProjectError(f"move failed: {exc}") from None
        return self.store.load(song_id)

    def split_and_mute(self, song_id: str, take_id: str) -> Song:
        """Take the singing out of the mix: a new version where the vocal lanes are muted, so the
        mix and every export is the instrumental. A take that has Lead, Ad-libs or Vocalisms lanes
        just mutes them. One with singing inside the Music or Sample lane gets that singing pulled
        out by the engine first, into Lead and Ad-libs lanes."""
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars and parent.lanes
        have = [x for x in VOCAL_LANES if x in parent.lanes]
        if have and all(x in parent.muted for x in have):
            raise ProjectError("the vocals are already muted in this version")
        if not have:
            ok, why = ready(self.settings, self.base.backend)
            if not ok:
                raise ProjectError(why)
        edit = {
            "kind": "split_vocals", "preset": "split_vocals", "label": "Vocals split and muted",
            "start_bar": 1, "end_bar": parent.bars, "lanes": have or ["lead", "adlibs"],
            "prompt": "", "removed": [],
        }  # fmt: skip
        updated, [take] = self.studio._new_takes(song_id, parent, 1, edit, "processing")
        notes: list[str] = []
        try:
            lanes, sr = self.studio._lane_audio(song_id, parent)
            if not have:
                lanes, report = self._pull_vocals(song_id, take, lanes, sr)
                notes = report.pop("warnings", [])
                analysis = {"edit": {}, "notes": notes, "vocal_split": report}
                have = [x for x in VOCAL_LANES if x in lanes]
            else:
                analysis = {"edit": {}, "notes": []}
            self.base._mark(song_id, take.id, muted=sorted({*parent.muted, *have}))
            self.studio._save(song_id, take, lanes, sr, analysis)
        except Exception as exc:  # noqa: BLE001
            self.base._mark(song_id, take.id, status="failed", error=f"split failed: {exc}")
            raise ProjectError(f"split failed: {exc}") from None
        return self.store.load(song_id)

    def _pull_vocals(
        self, song_id: str, take: Take, lanes: dict[str, np.ndarray], sr: int
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        harmonic = [x for x in ("music", "sample") if x in lanes]
        if not harmonic:
            raise ProjectError("this version has no Music or Sample lane to take vocals from")
        src_mix = sum(lanes[x] for x in harmonic)
        folder = self.store.audio_dir(song_id) / "_tmp"
        folder.mkdir(parents=True, exist_ok=True)
        src = folder / f"split-src-{take.id}.wav"
        sf.write(str(src), np.clip(src_mix, -1.0, 1.0), sr, subtype="PCM_24")
        stems: dict[str, np.ndarray] = {}
        try:
            for name, track in (
                ("vocal", self.settings.acestep_lead_track),
                ("backing", self.settings.acestep_backing_track),
            ):
                spec = JobSpec(
                    JobType.EXTRACT, track=track, model="base", source_audio=src,
                    duration_s=max(10.0, len(src_mix) / sr), seed=take.seed,
                    label=f"extract/{track}",
                )  # fmt: skip
                out = Path(self._job(song_id, take, spec))
                try:
                    data, asr = sf.read(str(out), dtype="float32", always_2d=True)
                finally:
                    out.unlink(missing_ok=True)
                stems[name] = _fit_length(_to_stereo(data, asr, sr), len(src_mix))
        finally:
            src.unlink(missing_ok=True)
        fit = fit_vocal(src_mix, stems["vocal"], sr)
        if fit["fit_pct"] < FIT_WARN_PCT:
            raise ProjectError(
                "no clear singing was found in the Music or Sample lane, so nothing was split"
            )
        lag, gain = int(round(fit["lag"])), fit["gain"]
        voice = shift_audio(stems["vocal"], lag) * gain
        back = shift_audio(stems["backing"], lag) * gain
        lead = (voice - back).astype("float32")
        # take the voice out of the lanes it came from, in proportion to how loud each was
        weights = {x: float(np.sum(lanes[x] ** 2)) + 1e-12 for x in harmonic}
        total = sum(weights.values())
        out_lanes = dict(lanes)
        for x in harmonic:
            out_lanes[x] = (lanes[x] - voice * (weights[x] / total)).astype("float32")
        out_lanes["lead"] = lead
        out_lanes["adlibs"] = back.astype("float32")
        leftover = 100.0 * float(
            np.sqrt(np.mean((src_mix - (sum(out_lanes[x] for x in harmonic) + voice)) ** 2))
            / (np.sqrt(np.mean(src_mix**2)) + 1e-12)
        )
        return out_lanes, {
            "vocal_fit_pct": round(fit["fit_pct"], 1),
            "leftover_pct": round(leftover, 3),
            "warnings": [],
        }

    def set_vocals_on(self, song_id: str, take_id: str, on: bool) -> Song:
        """Switch the vocal lanes in or out of the mix and the exports. The audio does not change,
        so this changes the take itself, like a mute button, rather than making a new version;
        edits made on top of it keep the setting."""

        def change(s: Song) -> None:
            take = self.studio._base_take(s, take_id)
            have = [x for x in VOCAL_LANES if x in (take.lanes or {})]
            if not have:
                raise ProjectError("this version has no vocals to switch on or off")
            rest = [x for x in take.muted if x not in VOCAL_LANES]
            take.muted = rest if on else sorted({*rest, *have})

        return self.store.update(song_id, change)

    def place_lead(
        self, song_id: str, take_id: str, asset: str, start_bar: int, gain_db: float
    ) -> Song:
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars
        if not 1 <= start_bar <= parent.bars:
            raise ProjectError(f"start bar must be 1 to {parent.bars}")
        path = self.store.assets_dir(song_id) / safe_asset_name(asset)
        if not path.is_file():
            raise ProjectError(f"{asset!r} has not been uploaded")
        edit = {
            "kind": "own_lead", "preset": "own_lead", "label": "Your own lead",
            "start_bar": start_bar, "end_bar": parent.bars, "lanes": ["lead"], "prompt": asset,
            "removed": [], "gain_db": gain_db,
        }  # fmt: skip
        updated, [take] = self.studio._new_takes(song_id, parent, 1, edit, "processing")
        try:
            lanes, sr = self.studio._lane_audio(song_id, parent)
            n = len(lanes["drums"])
            data, asr = read_audio_any(path)
            clip = to_stereo(data, asr, sr) * 10 ** (gain_db / 20)
            s = bar_sample(start_bar, n, parent.tempo)
            lead = np.zeros((n, 2), dtype="float32")
            m = min(len(clip), n - s)
            lead[s : s + m] = clip[:m]
            notes = []
            if m < len(clip):
                notes.append(
                    f"the file runs {(len(clip) - m) / sr:.1f} s past the end of the song and was cut"
                )
            lanes["lead"] = lead
            self.studio._save(
                song_id, take, lanes, sr,
                {"edit": {"end_bar": min(parent.bars, start_bar + int(m / n * parent.bars))}, "notes": notes},
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001
            self.base._mark(
                song_id, take.id, status="failed", error=f"placing the lead failed: {exc}"
            )
            raise ProjectError(f"placing the lead failed: {exc}") from None
        return self.store.load(song_id)

    def add_instrument(
        self, song_id: str, take_id: str, instrument: str, start_bar: int, end_bar: int, count: int
    ) -> Song:
        """ "Add instrument here": one instrument over the selected bars, on a lane of its own."""
        ok, why = ready(self.settings, self.base.backend)
        if not ok:
            raise ProjectError(why)
        if instrument not in INSTRUMENTS:
            raise ProjectError("pick an instrument from the list")
        if not 1 <= count <= 4:
            raise ProjectError("versions must be 1 to 4")
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        assert parent.bars
        region = Region(start_bar, end_bar)
        try:
            region.check(parent.bars)
        except ValueError as exc:
            raise ProjectError(str(exc)) from None
        if end_bar - start_bar + 1 > MAX_VOCAL_BARS:
            raise ProjectError(f"add an instrument to at most {MAX_VOCAL_BARS} bars at a time")
        inst = INSTRUMENTS[instrument]
        lane = INSTRUMENT_PREFIX + instrument
        phrase = inst.for_subgenre(song.brief.subgenre)
        step = Step(
            "instrument",
            song.arrangement.sections[0],
            start_bar,
            end_bar,
            phrase,
            "[Instrumental]",
            lane=lane,
            track=instrument_track(instrument),
            target_db=-22.0,
        )
        edit = {
            "kind": "instrument", "preset": "add_instrument", "label": f"Add {inst.label}",
            "start_bar": start_bar, "end_bar": end_bar, "lanes": [lane], "prompt": phrase,
            "removed": [], "steps_total": 1, "steps_done": 0, "failed": [],
        }  # fmt: skip
        updated, created = self.studio._new_takes(song_id, parent, count, edit, "queued")
        for k, take in enumerate(created):
            self._runner.submit(self._run_take, song_id, parent, take, [step], "", k)
        return updated

    # -- the run ---------------------------------------------------------------------------------
    def _run_take(
        self,
        song_id: str,
        parent: Take,
        take: Take,
        steps: list[Step],
        voice: str,
        k: int,
        fresh: bool = False,
    ) -> None:
        """Make the steps into the take's lanes. `fresh` starts every vocal lane from silence, so a
        section the new run leaves out has no old vocals left in it."""
        try:
            song = self.store.load(song_id)
            if all(t.id != take.id for t in song.takes):
                return  # deleted while it waited
            lanes, sr = self.studio._lane_audio(song_id, parent)
            n = len(lanes["drums"])
            for lane in {
                *(VOCAL_LANES if any(st.layer != "instrument" for st in steps) else ()),
                *(st.target for st in steps),
            }:
                lanes.setdefault(lane, np.zeros((n, 2), dtype="float32"))
            if fresh:
                for lane in VOCAL_LANES:
                    lanes[lane] = np.zeros((n, 2), dtype="float32")
            caption = re.sub(r",?\s*instrumental, no vocals\s*$", "", parent.caption).strip(", ")
            outcomes: list[StepOutcome] = []
            for step in steps:
                self.base._mark(song_id, take.id, status="running")
                try:
                    notes = self._do_step(song_id, parent, take, lanes, sr, step, caption, voice, k)
                    outcomes.append(StepOutcome(step, True, notes=notes))
                except Exception as exc:  # noqa: BLE001 - keep what the other steps made
                    log.warning("vocal step %s failed: %s", step.label, exc)
                    outcomes.append(StepOutcome(step, False, error=str(exc)))
                self._progress(song_id, take, steps, outcomes)
            done = [o for o in outcomes if o.ok]
            if not done:
                first = outcomes[0].error if outcomes else "nothing to do"
                self.base._mark(
                    song_id, take.id, status="failed", error=f"{outcomes[0].step.label}: {first}"
                )
                return
            self.base._mark(song_id, take.id, status="processing")
            notes = [f"{o.step.label}: {n}" for o in done for n in o.notes]
            self.studio._save(song_id, take, lanes, sr, {"edit": {}, "notes": notes})
        except Exception as exc:  # noqa: BLE001
            log.exception("vocal run failed for take %s", take.id)
            self.base._mark(song_id, take.id, status="failed", error=f"vocals failed: {exc}")

    def _progress(
        self, song_id: str, take: Take, steps: list[Step], outcomes: list[StepOutcome]
    ) -> None:
        edit = dict(take.edit or {})
        edit["steps_done"] = len(outcomes)
        edit["failed"] = [{"step": o.step.label, "error": o.error} for o in outcomes if not o.ok]
        take.edit = edit
        self.base._mark(song_id, take.id, edit=edit)

    def _source_mix(self, lanes: dict[str, np.ndarray], step: Step) -> np.ndarray:
        """What a step hears. A vocal layer: the beat plus the layers before it. An instrument:
        the beat, the sample and the other instruments, never the vocals."""
        if step.layer == "instrument":
            parts = [
                k
                for k in lanes
                if k in ("drums", "music", "sample")
                or (k.startswith(INSTRUMENT_PREFIX) and k != step.lane)
            ]
        else:
            parts = ["drums", "music", *(["sample"] if "sample" in lanes else [])]
            parts += LAYERS[: LAYERS.index(step.layer)]
        return np.clip(sum(lanes[p] for p in parts), -1.0, 1.0)

    def _do_step(
        self,
        song_id: str,
        parent: Take,
        take: Take,
        lanes: dict[str, np.ndarray],
        sr: int,
        step: Step,
        caption: str,
        voice: str,
        k: int,
    ) -> list[str]:
        assert parent.bars and parent.bpm
        n = len(lanes["drums"])
        s, e = bar_sample(step.start, n, parent.tempo), bar_sample(step.end + 1, n, parent.tempo)
        if step.copy_from:
            a, b = step.copy_from
            ss = bar_sample(a, n, parent.tempo)
            piece = lanes[step.target][ss : ss + (e - s)]
            lanes[step.target] = splice(lanes[step.target], piece, s, s, e, sr)
            return [f"copied from bars {a}–{b}"]

        region = Region(step.start, step.end)
        try:
            window = window_for(region, parent.bars, tempo=parent.tempo)
        except ValueError as exc:
            raise ProjectError(str(exc)) from None
        w0, w1 = (
            bar_sample(window.start, n, parent.tempo),
            bar_sample(window.end + 1, n, parent.tempo),
        )
        tempo = parent.tempo
        w0_s = tempo.start_s(window.start)
        bpm_here = round(tempo.bpm_at(region.start))
        src_mix = self._source_mix(lanes, step)[w0:w1]
        folder = self.store.audio_dir(song_id) / "_tmp"
        folder.mkdir(parents=True, exist_ok=True)
        src = folder / f"vocal-src-{take.id}-{step.target}-{step.start}.wav"
        sf.write(str(src), src_mix, sr, subtype="PCM_24")
        track = step.track or (
            self.settings.acestep_lead_track
            if step.layer == "lead"
            else self.settings.acestep_backing_track
        )
        prompt = ", ".join(x for x in (caption, voice, step.detail) if x)
        common = {
            "prompt": prompt, "lyrics": step.lyrics, "duration_s": tempo.start_s(window.end + 1) - w0_s,
            "bpm": bpm_here, "key": parent.key, "seed": self.base_seed(song_id) + k,
            "start_s": tempo.start_s(region.start) - w0_s,
            "end_s": tempo.start_s(region.end + 1) - w0_s,
        }  # fmt: skip
        outputs: list[Path] = []
        try:
            if self.settings.vocal_path == "extract":
                mid = self._job(
                    song_id, take,
                    JobSpec(JobType.REPAINT, source_audio=src, label=f"repaint/{step.target}", **common),
                )  # fmt: skip
                spec = JobSpec(
                    JobType.EXTRACT, track=track, model="base", source_audio=Path(mid),
                    duration_s=common["duration_s"], bpm=bpm_here, seed=common["seed"],
                    label=f"extract/{track}",
                )  # fmt: skip
                outputs.append(Path(self._job(song_id, take, spec)))
                outputs.append(Path(mid))
            else:
                spec = JobSpec(
                    JobType.LEGO, track=track, model="base", source_audio=src,
                    label=f"lego/{track}", **common,
                )  # fmt: skip
                outputs.append(Path(self._job(song_id, take, spec)))
        finally:
            src.unlink(missing_ok=True)
        stem_path = outputs[0]
        try:
            return self._place(
                lanes, sr, step, stem_path, src_mix, window, w0, s, e, n, parent.bars
            )
        finally:
            for p in outputs:
                p.unlink(missing_ok=True)

    def base_seed(self, song_id: str) -> int:
        return self.store.load(song_id).brief.seed

    def _job(self, song_id: str, take: Take, spec: JobSpec) -> str:
        done = threading.Event()
        box: dict[str, JobResult | None] = {"result": None}

        def finished(record: Any) -> None:
            box["result"] = record.result
            done.set()

        self.base.jobs.submit(
            self.base.backend,
            spec,
            out_dir=self.store.audio_dir(song_id) / "_tmp",
            before=lambda: self.base.manager.ensure(self.base.backend),
            on_done=finished,
        )
        if not done.wait(timeout=self.settings.job_timeout_s * 2 + 60):
            raise TimeoutError("the engine did not answer in time")
        result = box["result"]
        if result is None or result.status != "ok" or not result.outputs:
            raise RuntimeError(
                result.error if result and result.error else "the engine returned no audio"
            )
        return result.outputs[0]

    def _place(
        self,
        lanes: dict[str, np.ndarray],
        sr: int,
        step: Step,
        stem_path: Path,
        src_mix: np.ndarray,
        window: Region,
        w0: int,
        s: int,
        e: int,
        n: int,
        total_bars: int,
    ) -> list[str]:
        data, asr = _read(stem_path)
        stem = _to_sr(_stereo(data), asr, sr)
        want = len(src_mix)
        notes: list[str] = []
        if abs(len(stem) - want) > sr * 0.05:
            notes.append(f"engine returned {len(stem) / sr:.2f} s for {want / sr:.2f} s")
        stem = stem[:want] if len(stem) >= want else np.pad(stem, ((0, want - len(stem)), (0, 0)))
        a, b = s - w0, e - w0
        level = rms(stem[a:b])
        if level < 1e-5:
            raise RuntimeError("the engine returned silence")
        want_rms = 10 ** (
            (step.target_db if step.target_db is not None else TARGET_RMS_DB[step.layer]) / 20
        )
        gain = float(
            np.clip(want_rms / level, 10 ** (-MAX_LEVEL_DB / 20), 10 ** (MAX_LEVEL_DB / 20))
        )
        stem = (stem * gain).astype("float32")
        # a vocal stem that moves with the beat probably has the beat inside it
        lag, match = measure_shift(src_mix[a:b], stem[a:b], sr)
        if match >= BLEED_MATCH:
            notes.append(
                f"the file follows the beat's rhythm closely ({match:.2f}); it may contain the beat, "
                "so listen on its own and consider HHS_VOCAL_PATH=extract"
            )
        lanes[step.target] = splice(lanes[step.target], stem, w0, s, e, sr)
        notes.append(f"level {20 * np.log10(gain):+.1f} dB")
        return notes
