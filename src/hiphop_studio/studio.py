"""Studio (R3): fix part of a song take by describing it.

An edit never changes a take. It makes a new take that is a copy of its parent with a few bars
replaced, so every version stays playable, A/B needs no re-render and undo is picking the parent.
The parent chain is the history."""

from __future__ import annotations

import logging
import shutil
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from .arrangement import (
    ALL_LANES,
    LANE_LABELS,
    LANES,
    MAX_TOTAL_BARS,
    VOCAL_LANES,
    is_lane,
    lane_label,
    new_id,
    order_lanes,
)
from .banned import filter_text
from .jobs import JobSpec, JobType
from .phrases import SECTION_LABELS
from .projects import NotFound, ProjectError, ProjectStore, Song, Take
from .prompt import INSTRUMENTAL_LYRICS
from .queue import JobRecord
from .regions import (
    CONTEXT_BARS,
    MAX_REGION_BARS,
    MAX_SHIFT_MS,
    XFADE_MS,
    Region,
    bar_sample,
    level_gain,
    measure_shift,
    shift_audio,
    splice,
    window_for,
)
from .render import write_flac
from .sectionmap import (
    check_sections,
    first_bars,
    joins_for,
    rearrange_audio,
    take_arrangement,
    take_sections,
)
from .sketch import BUSY, MAX_PENDING, SketchService
from .songrender import SongRenderer
from .stems import split_drums_music
from .tempomap import TempoMap

log = logging.getLogger(__name__)
MIN_MATCH = 0.3  # below this the timing check is not trusted and nothing is shifted
MIN_SHIFT_MS = 2.0


@dataclass(frozen=True)
class StudioPreset:
    id: str
    label: str
    help: str
    lanes: tuple[str, ...]
    region: str  # selection | last_bar | bar_before | to_section_end
    phrase: str = ""  # added to the take's caption; empty for free text and copy
    job: str = "repaint"  # repaint | copy | event | lego | vocal | clear
    available: bool = True
    why: str = ""  # when not available
    layer: str = ""  # vocal presets: the layer they make
    overrides: tuple[tuple[str, str], ...] = ()  # vocal presets: what they set for that layer


PRESETS: tuple[StudioPreset, ...] = (
    StudioPreset(
        "harder_drums",
        "Harder drums",
        "Repaints the drums and 808 in the selection.",
        ("drums",),
        "selection",
        "harder hitting drums, punchier kick, tighter snare, more aggressive",
    ),
    StudioPreset(
        "hat_rolls",
        "Add hi-hat rolls",
        "Repaints the last bar of the selection with a hat roll.",
        ("drums",),
        "last_bar",
        "fast hi-hat roll, rolling triplet hats through the bar, same groove",
    ),
    StudioPreset(
        "fill_into_hook",
        "Fill into the next section",
        "Repaints the bar before the selection with a drum fill.",
        ("drums",),
        "bar_before",
        "short drum fill with a snare build leading into the next section",
    ),
    StudioPreset(
        "beat_switch",
        "Switch up the beat here",
        "Repaints from the selection's first bar to the end of its section: new drums and music, "
        "same tempo and key. For a new subgenre, key or tempo use Beat switch.",
        ("drums", "music"),
        "to_section_end",
        "beat switch, new drum pattern and a different feel, same key and tempo",
    ),
    StudioPreset(
        "free_text",
        "Describe it",
        "Repaints the selection as you describe it.",
        ("drums", "music"),
        "selection",
    ),
    StudioPreset(
        "copy_section",
        "Copy from another section",
        "Copies the audio of another bar range here. No AI, so repeated hooks match exactly.",
        ("drums", "music"),
        "selection",
        job="copy",
    ),
    StudioPreset(
        "strip_808",
        "Strip to 808",
        "Adds an 808-only event over the selection. No AI.",
        ("drums", "music"),
        "selection",
        job="event",
    ),
    StudioPreset(
        "redo_lead",
        "Redo the lead",
        "Makes the lead again for the sections in the selection, from "
        "their lyrics on the Arrangement tab.",
        ("lead",),
        "selection",
        job="vocal",
        layer="lead",
    ),
    StudioPreset(
        "more_adlibs",
        "More ad-libs",
        "Busy ad-libs over the beat and lead.",
        ("adlibs",),
        "selection",
        job="vocal",
        layer="adlibs",
        overrides=(("density", "busy"),),
    ),
    StudioPreset(
        "fewer_adlibs",
        "Fewer ad-libs",
        "A few short ad-libs over the beat and lead.",
        ("adlibs",),
        "selection",
        job="vocal",
        layer="adlibs",
        overrides=(("density", "sparse"),),
    ),
    StudioPreset(
        "echo_adlibs",
        "Echo the last words",
        "Ad-libs that echo the end of each line.",
        ("adlibs",),
        "selection",
        job="vocal",
        layer="adlibs",
        overrides=(("delivery", "echo"),),
    ),
    StudioPreset(
        "add_oohs",
        "Add oohs",
        "Soft sustained oohs under the selection.",
        ("vocalisms",),
        "selection",
        job="vocal",
        layer="vocalisms",
        overrides=(("kind", "ooh"),),
    ),
    StudioPreset(
        "add_hums",
        "Add hums",
        "Closed-mouth humming under the selection.",
        ("vocalisms",),
        "selection",
        job="vocal",
        layer="vocalisms",
        overrides=(("kind", "hum"),),
    ),
    StudioPreset(
        "add_chant",
        "Add a chant",
        "A shouted group chant in the selection.",
        ("vocalisms",),
        "selection",
        job="vocal",
        layer="vocalisms",
        overrides=(("kind", "chant"),),
    ),
    StudioPreset(
        "clear_vocals",
        "Clear a vocal layer here",
        "Silences the chosen vocal layer in the selection. No AI.",
        ("lead", "adlibs", "vocalisms"),
        "selection",
        job="clear",
    ),
    StudioPreset(
        "add_instrument",
        "Add an instrument here",
        "Makes one instrument over the beat in the selection and puts it on a lane of its own.",
        (),
        "selection",
        job="instrument",
    ),
    StudioPreset(
        "new_melody",
        "New melody, same chords",
        "Makes a new Music part over the rest. Needs the base model.",
        ("music",),
        "selection",
        job="lego",
        available=False,
        why="needs the base model, which arrives with vocals (R4)",
    ),
)
PRESET_BY_ID = {p.id: p for p in PRESETS}


def resolve_region(
    preset: StudioPreset, start: int, end: int, section_end: int | None, total_bars: int
) -> Region:
    """The bars the preset will change, given what the user selected."""
    if preset.region == "last_bar":
        region = Region(end, end)
    elif preset.region == "bar_before":
        if start <= 1:
            raise ProjectError("there is no bar before bar 1 to put a fill in")
        region = Region(start - 1, start - 1)
    elif preset.region == "to_section_end":
        region = Region(start, min(section_end or end, start + MAX_REGION_BARS - 1))
    else:
        region = Region(start, end)
    try:
        region.check(total_bars)
    except ValueError as exc:
        raise ProjectError(str(exc)) from None
    return region


def section_end_for(song: Song, take: Take, bar: int) -> int | None:
    for _sec, first, last in take_arrangement(song, take).section_ranges():
        if first <= bar <= last:
            return last
    return None


def beat_mix(lanes: dict[str, np.ndarray]) -> np.ndarray:
    """What an edit's engine hears: the beat, the sample and added instruments, never the vocals."""
    return sum(v for k, v in lanes.items() if k in LANES or k == "sample" or k.startswith("inst_"))


def preset_summary(vocals_ok: bool = True, vocals_why: str = "") -> list[dict[str, Any]]:
    out = []
    for p in PRESETS:
        ready = vocals_ok or p.job not in ("vocal", "instrument")
        out.append(
            {
                "id": p.id, "label": p.label, "help": p.help, "lanes": list(p.lanes),
                "region": p.region, "job": p.job, "layer": p.layer,
                "available": p.available and ready,
                "why": p.why if not p.available else ("" if ready else vocals_why),
            }
        )  # fmt: skip
    return out


def _read(path: Path) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return data, sr


def _to_sr(x: np.ndarray, sr: int, target: int) -> np.ndarray:
    if sr == target:
        return x
    from math import gcd

    g = gcd(sr, target)
    return signal.resample_poly(x, target // g, sr // g, axis=0).astype("float32")


def _stereo(x: np.ndarray) -> np.ndarray:
    return np.repeat(x, 2, axis=1) if x.shape[1] == 1 else x[:, :2]


class StudioService:
    def __init__(self, base: SketchService, renderer: SongRenderer) -> None:
        self.base = base
        self.store: ProjectStore = base.store
        self.renderer = renderer
        self._sources: dict[Path, int] = {}
        self._lock = threading.Lock()

    # -- helpers ---------------------------------------------------------------------------------
    def _base_take(self, song: Song, take_id: str) -> Take:
        take = song.take(take_id)
        if take.kind != "song" or take.status != "ok" or not take.lanes or not take.bars:
            raise ProjectError("pick a finished song take to edit")
        return take

    def _lane_audio(self, song_id: str, take: Take) -> tuple[dict[str, np.ndarray], int]:
        assert take.lanes
        lanes, sr = {}, 0
        for name in order_lanes(take.lanes):  # beat lanes, the sample, instruments and vocals
            if not is_lane(name):
                continue
            path = self.store.resolve_file(song_id, take.lanes[name])
            if not path.is_file():
                raise NotFound("a lane file is missing from the project folder")
            lanes[name], sr = _read(path)
        n = min(len(v) for v in lanes.values())
        return {k: v[:n] for k, v in lanes.items()}, sr

    def _check_lanes(self, lanes: list[str], allowed: tuple[str, ...] = LANES) -> list[str]:
        if not lanes or any(x not in allowed for x in lanes) or len(set(lanes)) != len(lanes):
            raise ProjectError(
                "pick Drums + 808, Music or both"
                if allowed == LANES
                else "pick lanes from " + ", ".join(lane_label(x) for x in allowed)
            )
        return [x for x in allowed if x in lanes]

    def _new_takes(
        self,
        song_id: str,
        parent: Take,
        count: int,
        edit: dict[str, Any],
        status: str,
        extra: dict[str, Any] | None = None,
    ) -> tuple[Song, list[Take]]:
        created: list[Take] = []

        def add(s: Song) -> None:
            pending = sum(t.status in BUSY for t in s.takes)
            if pending + count > MAX_PENDING:
                raise ProjectError(f"{pending} takes are already waiting; wait for them to finish")
            for _ in range(count):
                n = s.next_take_number
                s.next_take_number += 1
                take = Take(
                    id=f"t{n:08x}", number=n, seed=s.brief.seed + n - 1, engine=self.base.backend,
                    caption=parent.caption, key=parent.key, bpm=parent.bpm, kind="song",
                    tempo_map=parent.tempo_map, bars=parent.bars, structure=parent.structure, grid=parent.grid,
                    split=parent.split, parent=parent.id, edit=dict(edit), status=status,  # type: ignore[arg-type]
                    muted=list(parent.muted), sections=take_sections(s, parent),
                    lyrics=dict(parent.lyrics) if parent.lyrics else None,
                )  # fmt: skip
                for k, v in (extra or {}).items():
                    setattr(take, k, v)
                s.takes.append(take)
                created.append(take)

        return self.store.update(song_id, add), created

    # -- repaint ---------------------------------------------------------------------------------
    def edit(
        self,
        song_id: str,
        take_id: str,
        preset_id: str | None,
        prompt: str,
        start_bar: int,
        end_bar: int,
        lanes: list[str] | None,
        count: int,
    ) -> Song:
        song = self.store.load(song_id)
        parent = self._base_take(song, take_id)
        assert parent.bars and parent.bpm
        preset = PRESET_BY_ID.get(preset_id or "free_text")
        if preset is None:
            raise ProjectError("unknown preset")
        if not preset.available:
            raise ProjectError(f"{preset.label} {preset.why}")
        if preset.job != "repaint":
            raise ProjectError("that preset is not a repaint")
        if not 1 <= count <= 4:
            raise ProjectError("takes per edit must be 1 to 4")
        region = resolve_region(
            preset, start_bar, end_bar, section_end_for(song, parent, start_bar), parent.bars
        )
        target = self._check_lanes(lanes or list(preset.lanes))
        text, removed = (
            filter_text(prompt.strip(), song.brief.subgenre) if prompt.strip() else ("", [])
        )
        if preset.id == "free_text" and not text:
            raise ProjectError("describe what you want changed")
        phrase = ", ".join(x for x in (preset.phrase, text) if x)
        try:
            window = window_for(region, parent.bars, tempo=parent.tempo)
        except ValueError as exc:
            raise ProjectError(str(exc)) from None
        edit = {
            "kind": "repaint", "preset": preset.id, "label": preset.label,
            "start_bar": region.start, "end_bar": region.end, "lanes": target,
            "prompt": phrase, "removed": removed,
        }  # fmt: skip
        src = self._write_source(song_id, parent, window)
        updated, created = self._new_takes(song_id, parent, count, edit, "queued")
        with self._lock:
            self._sources[src] = len(created)
        tempo = parent.tempo
        w0_s = tempo.start_s(window.start)
        spec_base = {
            "prompt": f"{parent.caption}, {phrase}", "lyrics": INSTRUMENTAL_LYRICS,
            "duration_s": tempo.start_s(window.end + 1) - w0_s,
            "bpm": round(tempo.bpm_at(region.start)), "key": parent.key,
            "source_audio": src,
            "start_s": tempo.start_s(region.start) - w0_s,
            "end_s": tempo.start_s(region.end + 1) - w0_s,
        }  # fmt: skip
        for take in created:
            spec = JobSpec(
                JobType.REPAINT, seed=take.seed, label=f"{song_id}/{take.id}", **spec_base
            )
            self.base.jobs.submit(
                self.base.backend,
                spec,
                out_dir=self.store.audio_dir(song_id) / "_tmp",
                before=lambda: self.base.manager.ensure(self.base.backend),
                on_start=lambda _r, t=take: self.base._mark(song_id, t.id, status="running"),
                on_done=lambda r, t=take: self._finish(song_id, parent, t, window, src, r),
            )
        return updated

    def _write_source(self, song_id: str, parent: Take, window: Region) -> Path:
        lanes, sr = self._lane_audio(song_id, parent)
        mix = beat_mix(lanes)
        n = len(mix)
        a = bar_sample(window.start, n, parent.tempo)
        b = bar_sample(window.end + 1, n, parent.tempo)
        folder = self.store.audio_dir(song_id) / "_tmp"
        folder.mkdir(parents=True, exist_ok=True)
        path = (
            folder / f"edit-src-{parent.id}-{window.start}-{window.end}-{uuid.uuid4().hex[:8]}.wav"
        )
        sf.write(str(path), np.clip(mix[a:b], -1.0, 1.0), sr, subtype="PCM_24")
        return path

    def _release_source(self, src: Path) -> None:
        with self._lock:
            left = self._sources.get(src, 1) - 1
            if left <= 0:
                self._sources.pop(src, None)
                src.unlink(missing_ok=True)
            else:
                self._sources[src] = left

    def _finish(
        self, song_id: str, parent: Take, take: Take, window: Region, src: Path, record: JobRecord
    ) -> None:
        result = record.result
        assert result is not None
        if result.status != "ok" or not result.outputs:
            self.base._mark(
                song_id, take.id, status="failed", seconds=result.seconds,
                error=result.error or "the engine returned no audio",
            )  # fmt: skip
            self._release_source(src)
            return
        raw = self.store.audio_dir(song_id) / f"take-{take.id}-raw{Path(result.outputs[0]).suffix}"
        try:
            raw.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(result.outputs[0], str(raw))
        except OSError as exc:
            self.base._mark(song_id, take.id, status="failed", error=f"could not save audio: {exc}")
            self._release_source(src)
            return
        self.base._mark(song_id, take.id, status="processing", seconds=result.seconds)
        self.base._post.submit(self._postprocess, song_id, parent, take, window, src, raw, result)

    def _postprocess(
        self,
        song_id: str,
        parent: Take,
        take: Take,
        window: Region,
        src: Path,
        raw: Path,
        result: Any,
    ) -> None:
        try:
            assert take.edit and parent.bars
            lanes, sr = self._lane_audio(song_id, parent)
            region = Region(take.edit["start_bar"], take.edit["end_bar"])
            out, report = self._repaint_into(
                lanes, sr, parent, window, region, take.edit["lanes"], raw
            )
            self._save(
                song_id,
                take,
                out,
                sr,
                {"edit": {**take.edit, **report}, "notes": list(result.notes)},
            )
            raw.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001
            log.exception("studio edit failed for take %s", take.id)
            self.base._mark(song_id, take.id, status="failed", error=f"edit failed: {exc}")
        finally:
            self._release_source(src)

    def _repaint_into(
        self,
        lanes: dict[str, np.ndarray],
        sr: int,
        parent: Take,
        window: Region,
        region: Region,
        target: list[str],
        raw: Path,
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        """Splice the engine's repaint of `window` into `lanes` over `region`, for the `target`
        lanes, after matching its level and timing to the context bars it should have kept."""
        n = len(lanes["drums"])
        w0 = bar_sample(window.start, n, parent.tempo)
        w1 = bar_sample(window.end + 1, n, parent.tempo)
        s = bar_sample(region.start, n, parent.tempo)
        e = bar_sample(region.end + 1, n, parent.tempo)
        new, nsr = _read(raw)
        new = _to_sr(_stereo(new), nsr, sr)
        report: dict[str, Any] = {}
        want = w1 - w0
        if abs(len(new) - want) > sr * 0.05:
            report["length_note"] = (
                f"the engine returned {len(new) / sr:.2f} s for {want / sr:.2f} s of window"
            )
        new = new[:want] if len(new) >= want else np.pad(new, ((0, want - len(new)), (0, 0)))

        old_mix = beat_mix(lanes)[w0:w1]
        # context = the window without the region, which the engine was told to keep
        ctx = np.zeros(len(old_mix), dtype=bool)
        ctx[: s - w0] = True
        ctx[e - w0 :] = True
        report["context_s"] = round(float(ctx.sum()) / sr, 2)
        shift_ms, match = 0.0, 0.0
        if ctx.sum() >= sr // 2:
            # compare the longer of the two context stretches, which the engine should have kept
            before, after = s - w0, w1 - e
            if before >= after:
                a_old, a_new = old_mix[:before], new[:before]
            else:
                a_old, a_new = old_mix[e - w0 :], new[e - w0 :]
            lag, match = measure_shift(a_old, a_new, sr)
            if match >= MIN_MATCH and MIN_SHIFT_MS <= abs(lag) * 1000 <= MAX_SHIFT_MS:
                new = shift_audio(new, -int(round(lag * sr)))
                shift_ms = lag * 1000
            gain = level_gain(old_mix[ctx], new[ctx])
            new = (new * gain).astype("float32")
            report["gain_db"] = round(float(20 * np.log10(gain)), 2)
        report.update(shift_ms=round(shift_ms, 1), timing_match=round(float(match), 2))

        split = split_drums_music(new, sr)
        parts = {"drums": split.drums, "music": split.music}
        out = dict(lanes)  # vocal lanes ride along unchanged
        for name in target:
            out[name] = splice(lanes[name], parts[name], w0, s, e, sr)
        return out, report

    def _save(
        self, song_id: str, take: Take, lanes: dict[str, np.ndarray], sr: int, extra: dict[str, Any]
    ) -> None:
        self._write(song_id, take, lanes, sr, extra)
        self._finish_take(song_id, take.id)

    def _write(
        self, song_id: str, take: Take, lanes: dict[str, np.ndarray], sr: int, extra: dict[str, Any]
    ) -> None:
        """Write the take's lane files and mix; the take stays busy until _finish_take."""
        folder = self.store.audio_dir(song_id)
        files = {}
        for name in order_lanes(lanes):
            path = folder / f"take-{take.id}-{name}.flac"
            write_flac(path, lanes[name], sr)
            files[name] = f"audio/{path.name}"
        mix = np.clip(sum(lanes.values()), -1.0, 1.0)
        mix_path = folder / f"take-{take.id}.flac"
        write_flac(mix_path, mix, sr)
        edit = {**(take.edit or {}), **extra.pop("edit", {})}
        fields = {
            "file": f"audio/{mix_path.name}", "lanes": files, "duration_s": len(mix) / sr,
            "edit": edit or None, "analysis": extra,
        }  # fmt: skip
        self.base._mark(song_id, take.id, status="processing", **fields)

    def _finish_take(self, song_id: str, take_id: str) -> None:
        # render now, so playing or switching to this take is instant
        try:
            song = self.store.load(song_id)
            self.renderer.render_path(song, song.take(take_id))
        except Exception as exc:  # noqa: BLE001 - it renders on demand anyway
            log.warning("could not pre-render take %s: %s", take_id, exc)
        self.base._mark(song_id, take_id, status="ok")

    # -- copy from another section ---------------------------------------------------------------
    def copy_section(
        self,
        song_id: str,
        take_id: str,
        source_start: int,
        target_start: int,
        bars: int,
        lanes: list[str] | None,
    ) -> Song:
        song = self.store.load(song_id)
        parent = self._base_take(song, take_id)
        assert parent.bars
        target = self._check_lanes(
            lanes or list(LANES),
            tuple(
                order_lanes(
                    ALL_LANES + tuple(k for k in (parent.lanes or {}) if k.startswith("inst_"))
                )
            ),
        )
        src, dst = (
            Region(source_start, source_start + bars - 1),
            Region(target_start, target_start + bars - 1),
        )
        for r in (src, dst):
            try:
                r.check(parent.bars)
            except ValueError as exc:
                raise ProjectError(str(exc)) from None
        if not (src.end < dst.start or dst.end < src.start):
            raise ProjectError("the two bar ranges overlap")
        tempo = parent.tempo
        if (
            tempo.switches_in(src.start, src.end)
            or tempo.switches_in(dst.start, dst.end)
            or tempo.bpm_at(src.start) != tempo.bpm_at(dst.start)
        ):
            raise ProjectError("those bars are at different tempos because of the beat switch")
        edit = {
            "kind": "copy", "preset": "copy_section", "label": "Copy from another section",
            "start_bar": dst.start, "end_bar": dst.end, "lanes": target,
            "source_start": src.start, "source_end": src.end, "prompt": "", "removed": [],
        }  # fmt: skip
        missing = [lane_label(x) for x in target if x not in (parent.lanes or {})]
        if missing:
            raise ProjectError(f"this take has no {', '.join(missing)} yet")
        updated, [take] = self._new_takes(song_id, parent, 1, edit, "processing")
        try:
            lanes_audio, sr = self._lane_audio(song_id, parent)
            n = len(lanes_audio["drums"])
            ss = bar_sample(src.start, n, parent.tempo)
            ds, de = (
                bar_sample(dst.start, n, parent.tempo),
                bar_sample(dst.end + 1, n, parent.tempo),
            )
            m = de - ds  # same bar count, so the lengths differ by a sample of rounding at most
            h = max(1, int(sr * XFADE_MS / 2000))
            out = {}
            for name in lanes_audio:
                x = lanes_audio[name]
                if name not in target:
                    out[name] = x
                    continue
                # the piece runs half a fade beyond the source on both sides, so the join is a
                # real crossfade between the old audio and the source's neighbours
                lo = h if ss - h >= 0 and ds - h >= 0 else 0
                hi = h if ss + m + h <= n and de + h <= n else 0
                piece = x[ss - lo : ss + m + hi]
                out[name] = splice(x, piece, ds - lo, ds, de, sr)
            self._save(song_id, take, out, sr, {"edit": {}, "notes": []})
        except Exception as exc:  # noqa: BLE001
            self.base._mark(song_id, take.id, status="failed", error=f"copy failed: {exc}")
            if isinstance(exc, ProjectError):
                raise
            raise ProjectError(f"copy failed: {exc}") from None
        return self.store.load(song_id)

    # -- section map and rearrange --------------------------------------------------------------
    def set_sections(self, song_id: str, take_id: str, sections: list[dict[str, Any]]) -> Song:
        """Fix where the sections are in a take, or rename them. The audio does not change, so
        this changes the take itself rather than making a new one."""

        def change(s: Song) -> None:
            take = self._base_take(s, take_id)
            assert take.bars
            take.sections = check_sections(sections, take.bars)

        return self.store.update(song_id, change)

    def rearrange(
        self,
        song_id: str,
        take_id: str,
        order: list[int],
        smooth: bool,
        fresh: list[int] | None = None,
    ) -> Song:
        """A new take with the sections in `order` (indexes into the take's sections; a section
        may repeat, or be left out, so the song can get longer or shorter). The audio is cut on the
        bar lines and joined with a short crossfade. Then the engine works through the steps, one
        after another: each position in `fresh` (a repeated section) is made again as new music
        in the same sound, and with `smooth` the two bars around every other new join are
        repainted, so the song flows across it instead of cutting."""
        song = self.store.load(song_id)
        parent = self._base_take(song, take_id)
        assert parent.bars and parent.bpm
        current = take_sections(song, parent)
        fresh = sorted(set(fresh or []))
        if not order or any(not 0 <= i < len(current) for i in order):
            raise ProjectError("pick sections the song has")
        if order == list(range(len(current))) and not fresh:
            raise ProjectError("that is the order the song already has")
        if any(not 0 <= k < len(order) for k in fresh):
            raise ProjectError("a new section must be one of the sections in the new order")
        if parent.tempo.uniform_bpm is None:
            raise ProjectError("a song with a beat switch cannot be rearranged yet")
        new_map = []
        for k, i in enumerate(order):
            x = dict(current[i])
            if k in fresh:
                if x["bars"] > MAX_REGION_BARS:
                    raise ProjectError(f"a new section is at most {MAX_REGION_BARS} bars")
                x.update(id=new_id(), name="")  # new music, so no lyrics of its own yet
            new_map.append(x)
        bars = sum(x["bars"] for x in new_map)
        if not 4 <= bars <= MAX_TOTAL_BARS:
            raise ProjectError(
                f"the song must be 4 to {MAX_TOTAL_BARS} bars (this would be {bars})"
            )
        starts = first_bars(new_map)
        steps: list[dict[str, Any]] = [
            {"kind": "fresh", "start": starts[k], "end": starts[k] + new_map[k]["bars"] - 1,
             "into": new_map[k]["kind"]}
            for k in fresh
        ]  # fmt: skip
        # a new section is repainted with a bar of context each side, which already joins it
        joins = [k for k in joins_for(order) if k not in fresh and k - 1 not in fresh]
        if smooth:
            steps += [
                {"kind": "join", "start": starts[k] - 1, "end": starts[k], "into": new_map[k]["kind"]}
                for k in joins
            ]  # fmt: skip
        removed = len(set(range(len(current))) - set(order))
        added = len(order) - len(current) + removed
        label = (
            "Add a section" if added > 0 and not removed
            else "Remove a section" if removed and added <= 0 and len(order) < len(current)
            else "Rearrange sections"
        )  # fmt: skip
        edit = {
            "kind": "rearrange", "preset": "rearrange", "label": label,
            "start_bar": 1, "end_bar": bars, "lanes": list(LANES), "order": order,
            "fresh": fresh, "joins": [starts[k] for k in joins], "smooth": smooth, "steps": steps,
            "prompt": "", "removed": [], "failed": [], "steps_total": len(steps), "steps_done": 0,
        }  # fmt: skip
        updated, [take] = self._new_takes(
            song_id, parent, 1, edit, "processing", extra={"sections": new_map, "bars": bars}
        )
        try:
            lanes, sr = self._lane_audio(song_id, parent)
            n = len(lanes["drums"])
            spans = [
                (bar_sample(b, n, parent.tempo), bar_sample(b + x["bars"], n, parent.tempo))
                for b, x in zip(first_bars(current), current, strict=True)
            ]
            fade = max(1, int(sr * XFADE_MS / 2000))
            out = {k: rearrange_audio(v, spans, order, fade) for k, v in lanes.items()}
            # a new section's vocals would be the old words over new music: it starts without
            m = len(out["drums"])
            tempo = TempoMap.from_list(None, parent.bpm, bars)
            for k in fresh:
                a = bar_sample(starts[k], m, tempo)
                b = bar_sample(starts[k] + new_map[k]["bars"], m, tempo)
                for name in out:
                    if name in VOCAL_LANES:
                        out[name][a:b] = 0.0
            self._write(song_id, take, out, sr, {"edit": {}, "notes": []})
        except Exception as exc:  # noqa: BLE001
            log.exception("rearrange failed for take %s", take.id)
            self.base._mark(song_id, take.id, status="failed", error=f"rearrange failed: {exc}")
            raise ProjectError(f"rearrange failed: {exc}") from None
        if steps:
            self._smooth_next(song_id, take.id, 0)
        else:
            self._finish_take(song_id, take.id)
        return self.store.load(song_id)

    def _smooth_next(self, song_id: str, take_id: str, k: int) -> None:
        """Run step k of a rearranged take (make a section new, or repaint a join), or finish it
        after the last."""
        try:
            song = self.store.load(song_id)
            take = song.take(take_id)
        except NotFound:
            return  # deleted while it worked
        assert take.edit and take.bars
        steps: list[dict[str, Any]] = take.edit["steps"]
        if k >= len(steps):
            self._finish_take(song_id, take_id)
            return
        step = steps[k]
        region = Region(step["start"], step["end"])
        window = window_for(region, take.bars, tempo=take.tempo)
        kind = SECTION_LABELS.get(step["into"], "next section").lower()
        phrase = (
            f"{kind}, a new part in the same sound, groove and key, flowing from what comes before"
            if step["kind"] == "fresh"
            else f"seamless transition into the {kind}, continuous groove, same sound"
        )
        src = self._write_source(song_id, take, window)
        with self._lock:
            self._sources[src] = 1
        tempo = take.tempo
        w0_s = tempo.start_s(window.start)
        spec = JobSpec(
            JobType.REPAINT,
            seed=take.seed + k,
            label=f"{song_id}/{take.id}/join{k + 1}",
            prompt=f"{take.caption}, {phrase}",
            lyrics=INSTRUMENTAL_LYRICS,
            duration_s=tempo.start_s(window.end + 1) - w0_s,
            bpm=round(tempo.bpm_at(region.start)),
            key=take.key,
            source_audio=src,
            start_s=tempo.start_s(region.start) - w0_s,
            end_s=tempo.start_s(region.end + 1) - w0_s,
        )
        self.base.jobs.submit(
            self.base.backend,
            spec,
            out_dir=self.store.audio_dir(song_id) / "_tmp",
            before=lambda: self.base.manager.ensure(self.base.backend),
            on_start=lambda _r: self.base._mark(song_id, take_id, status="running"),
            on_done=lambda r: self._smooth_done(song_id, take_id, k, region, window, src, r),
        )

    def _smooth_done(
        self,
        song_id: str,
        take_id: str,
        k: int,
        region: Region,
        window: Region,
        src: Path,
        record: JobRecord,
    ) -> None:
        result = record.result
        assert result is not None
        if result.status != "ok" or not result.outputs:
            self._release_source(src)
            self._join_failed(song_id, take_id, k, result.error or "the engine returned no audio")
            return
        raw = (
            self.store.audio_dir(song_id)
            / f"take-{take_id}-join{k + 1}{Path(result.outputs[0]).suffix}"
        )
        try:
            shutil.move(result.outputs[0], str(raw))
        except OSError as exc:
            self._release_source(src)
            self._join_failed(song_id, take_id, k, f"could not save audio: {exc}")
            return
        self.base._mark(song_id, take_id, status="processing")
        self.base._post.submit(self._smooth_post, song_id, take_id, k, region, window, src, raw)

    def _smooth_post(
        self,
        song_id: str,
        take_id: str,
        k: int,
        region: Region,
        window: Region,
        src: Path,
        raw: Path,
    ) -> None:
        try:
            take = self.store.load(song_id).take(take_id)
            lanes, sr = self._lane_audio(song_id, take)
            out, report = self._repaint_into(lanes, sr, take, window, region, list(LANES), raw)
            assert take.edit is not None
            done = {**take.edit, "steps_done": k + 1}
            step = take.edit["steps"][k]
            done.setdefault("smoothed", []).append({**step, "bar": region.end, **report})
            self._write(song_id, take, out, sr, {"edit": done, "notes": []})
            raw.unlink(missing_ok=True)
        except NotFound:
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("smoothing join %d of take %s failed", k + 1, take_id)
            self._join_failed(song_id, take_id, k, str(exc))
            return
        finally:
            self._release_source(src)
        self._smooth_next(song_id, take_id, k + 1)

    def _join_failed(self, song_id: str, take_id: str, k: int, error: str) -> None:
        """A join the engine could not smooth keeps its plain crossfade; the others still run."""
        try:
            take = self.store.load(song_id).take(take_id)
        except NotFound:
            return
        assert take.edit is not None
        step = take.edit["steps"][k]
        what = (
            f"making bars {step['start']}–{step['end']} new"
            if step["kind"] == "fresh"
            else f"smoothing the join at bar {step['end']}"
        )
        failed = [
            *take.edit.get("failed", []),
            {"step": what, "error": error},
        ]
        self.base._mark(song_id, take_id, edit={**take.edit, "failed": failed, "steps_done": k + 1})
        self._smooth_next(song_id, take_id, k + 1)


__all__ = ["CONTEXT_BARS", "LANE_LABELS", "PRESETS", "StudioService", "preset_summary"]
