"""Bring in vocals: put a voice from another file on a vocal lane of the version being edited.

The file is either just vocals, or a whole song whose vocals are isolated first. A song recorded on
this very beat is lined up against it; any other song gets its own tempo, first bar and key read, so
it can be stretched to this version and placed on the bar grid."""

from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from . import align
from .arrangement import LANE_LABELS, VOCAL_LANES
from .gridlock import stretch
from .importer import SR, analyse_audio, load_audio
from .keycheck import NOTES
from .projects import NotFound, ProjectError, Song, Take
from .samples import pitch_shift
from .separate import Separation
from .songrender import safe_asset_name, to_stereo
from .studio import StudioService
from .tempomap import TempoMap

log = logging.getLogger(__name__)

MODES = ("song", "vocals")
MAX_STRETCH = 0.12  # the same limit the sample flow has
DRIFT_S = 0.02  # a tempo difference that moves the end less than this is left alone
TEMPO_DIFFERS = 0.004
FADE_S = 0.01
CHECK_BARS = 4


def closest_tempo(file_bpm: float, song_bpm: float) -> float:
    """The file's tempo, halved or doubled if that brings it closer to the song's."""
    return min((file_bpm, file_bpm * 2, file_bpm / 2), key=lambda x: abs(math.log(song_bpm / x)))


def semitones_between(from_key: str, to_key: str) -> int:
    """The smallest shift that puts `from_key` on `to_key`, a major key counting as its relative
    minor (they share their notes)."""

    def tonic(key: str) -> int | None:
        parts = key.split()
        if len(parts) != 2 or parts[0] not in NOTES:
            return None
        return (NOTES.index(parts[0]) - (3 if parts[1] == "major" else 0)) % 12

    a, b = tonic(from_key), tonic(to_key)
    if a is None or b is None:
        return 0
    return (b - a + 6) % 12 - 6


def place(
    src: np.ndarray,
    sr: int,
    tempo: TempoMap,
    n: int,
    *,
    first_beat_s: float,
    file_bpm: float,
    src_bar: int = 1,
    dst_bar: int = 1,
    src_from: int | None = None,
    src_to: int | None = None,
    nudge_ms: float = 0.0,
    pitch: int = 0,
) -> tuple[np.ndarray, int, list[str]]:
    """The piece of `src` to lay on a lane of `n` samples, the sample it starts on, and notes.

    Bar `src_bar` of the file (counted from `first_beat_s` at `file_bpm`) lands on bar `dst_bar` of
    the song. With `src_from` and `src_to` only those bars of the file are used."""
    file_bar = 240.0 / file_bpm
    song_bpm = tempo.bpm_at(dst_bar)
    rate = song_bpm / file_bpm
    if abs(rate - 1.0) > MAX_STRETCH:
        raise ProjectError(
            f"the file is at {file_bpm:.1f} BPM and the song at {song_bpm:.1f}: too far apart to "
            "stretch. Read it at half or double time, or fix its tempo"
        )
    seconds = len(src) / sr
    s0, s1 = 0.0, seconds
    if src_from is not None or src_to is not None:
        lo, hi = src_from or 1, src_to or 10_000
        if hi < lo:
            raise ProjectError("the first file bar must come before the last")
        s0 = max(0.0, first_beat_s + (lo - 1) * file_bar)
        s1 = min(seconds, first_beat_s + hi * file_bar)
    if s1 - s0 < 0.05:
        raise ProjectError("those bars are outside the file")
    clip = src[int(round(s0 * sr)) : int(round(s1 * sr))]
    notes: list[str] = []
    if pitch:
        clip = pitch_shift(clip, pitch)
        notes.append(f"moved {pitch:+d} semitones")
    if abs(rate - 1.0) * (s1 - s0) > DRIFT_S:
        clip = stretch(clip, sr, rate, notes)
        notes.append(f"stretched from {file_bpm:.1f} to {song_bpm:.1f} BPM")
    else:
        rate = 1.0
    anchor = first_beat_s + (src_bar - 1) * file_bar
    at_s = tempo.start_s(dst_bar) + (s0 - anchor) / rate + nudge_ms / 1000.0
    at = tempo.sample(at_s, n)
    if at < 0:
        if -at > sr * FADE_S:
            notes.append(f"the first {-at / sr:.1f} s fall before the song starts and were cut")
        clip, at = clip[-at:], 0
    if at + len(clip) > n:
        over = (at + len(clip) - n) / sr
        if over > 0.1:
            notes.append(f"the last {over:.1f} s run past the end of the song and were cut")
        clip = clip[: max(0, n - at)]
    if len(clip) == 0:
        raise ProjectError("none of the file lands inside the song")
    return clip.astype("float32"), at, notes


def lay(lane: np.ndarray, clip: np.ndarray, at: int, sr: int, replace: bool) -> np.ndarray:
    """`lane` with `clip` from sample `at`: instead of what is there, or on top of it, with short
    fades so that neither clicks."""
    weight = np.ones(len(clip), dtype="float32")
    k = min(int(FADE_S * sr), len(clip) // 2)
    if k:
        weight[:k] = np.linspace(0.0, 1.0, k, dtype="float32")
        weight[-k:] = np.linspace(1.0, 0.0, k, dtype="float32")
    weight = weight[:, None]
    out = lane.copy()
    span = slice(at, at + len(clip))
    keep = out[span] * (1.0 - weight) if replace else out[span]
    out[span] = keep + clip * weight
    return out


class VocalImportService:
    def __init__(self, studio: StudioService, separation: Separation) -> None:
        self.studio = studio
        self.base = studio.base
        self.store = studio.store
        self.renderer = studio.renderer
        self.separation = separation
        self._runner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vocal-import")

    def close(self) -> None:
        self._runner.shutdown(wait=False, cancel_futures=True)

    def _inputs(self, song_id: str, take_id: str, asset: str, mode: str) -> tuple[Song, Take, Path]:
        if mode not in MODES:
            raise ProjectError("the file is a full song or just vocals")
        song = self.store.load(song_id)
        parent = self.studio._base_take(song, take_id)
        path = self.store.assets_dir(song_id) / safe_asset_name(asset)
        if not path.is_file():
            raise NotFound(f"{asset!r} has not been uploaded")
        return song, parent, path

    # -- look at the file ----------------------------------------------------------------------------
    def analyse(self, song_id: str, take_id: str, asset: str, mode: str) -> dict[str, Any]:
        song, parent, path = self._inputs(song_id, take_id, asset, mode)
        assert parent.bars
        tempo = parent.tempo
        song_bpm = tempo.bpm_at(1)
        audio = load_audio(path)
        out: dict[str, Any] = {
            "status": "vocals", "match_pct": None, "from_bar": None, "file_bpm": song_bpm,
            "first_beat_s": 0.0, "dst_bar": 1, "key": None, "song_key": parent.key,
            "semitones": 0, "song_bpm": song_bpm,
            "message": "Just vocals: placed as they are, from the bar you choose.",
        }  # fmt: skip
        if mode == "song":
            self._compare(song, parent, audio, out)
        bar = 240.0 / out["file_bpm"]
        out["file_bars"] = max(1, math.ceil((len(audio) / SR - out["first_beat_s"]) / bar - 0.05))
        return out

    def _compare(self, song: Song, parent: Take, audio: np.ndarray, out: dict[str, Any]) -> None:
        tempo, song_bpm = parent.tempo, out["song_bpm"]
        muted = sorted({*parent.muted, *VOCAL_LANES})
        # the mix as it was exported, Arrange events included, but without any voices
        rendered, sr = self.renderer.rendered(song, parent.model_copy(update={"muted": muted}))
        there = to_stereo(audio, SR, sr)
        match = align.find(rendered.mix, there, sr, CHECK_BARS * 240.0 / song_bpm)
        found = analyse_audio(audio)
        file_bpm = closest_tempo(found["bpm"], song_bpm)
        differs = abs(file_bpm - song_bpm) / song_bpm > TEMPO_DIFFERS
        out["key"] = found["key"]
        out["semitones"] = semitones_between(found["key"], parent.key)

        if match.status != "none" and not (differs and match.share < 0.5):
            offset = match.offset_s
            if offset <= 0.001:
                dst, first = 1, -offset
            else:
                dst = next(
                    (b for b in range(1, parent.bars + 1) if tempo.start_s(b) >= offset - 0.001),
                    parent.bars,
                )
                first = tempo.start_s(dst) - offset
            pct = round(100 * match.score)
            out.update(
                status=match.status, match_pct=pct, first_beat_s=first, dst_bar=dst,
                semitones=0,
            )  # fmt: skip
            if match.status == "on_beat":
                out["message"] = f"Recorded on this beat, lines up at bar {dst}, match {pct}%."
            else:
                bad = next(
                    (b for b in range(parent.bars, 0, -1)
                     if tempo.start_s(b) <= match.bad_at_s + 0.05),
                    1,
                )  # fmt: skip
                out["from_bar"] = bad
                out["message"] = (
                    f"This beat is in it (match {pct}%), but the layout differs from bar {bad}: a "
                    "part may have been cut or added. Rearrange this version first, place only "
                    "the bars that match, or import the song on its own."
                )
            return

        out.update(file_bpm=file_bpm, first_beat_s=found["first_beat_s"], match_pct=None)
        stretch_pct = abs(song_bpm / file_bpm - 1) * 100
        if differs:
            out["status"] = "tempo"
            message = (
                f"This is at {file_bpm:.1f} BPM and this version is {song_bpm:.0f} BPM, so it is "
                "not this version's beat. "
            )
            if abs(song_bpm / file_bpm - 1) <= MAX_STRETCH:
                message += f"Its vocals get stretched {stretch_pct:.1f}% to fit."
            else:
                message += "That is too far apart to stretch; check the file's tempo."
        else:
            out["status"] = "other"
            message = (
                f"Not on this beat (it is at {file_bpm:.1f} BPM). Its vocals go on the bar grid "
                "from its own first bar."
            )
        out["message"] = message

    # -- place it ------------------------------------------------------------------------------------
    def start(
        self,
        song_id: str,
        take_id: str,
        *,
        asset: str,
        mode: str,
        lane: str,
        gain_db: float,
        replace: bool,
        **where: Any,
    ) -> Song:
        _song, parent, path = self._inputs(song_id, take_id, asset, mode)
        assert parent.bars
        if lane not in VOCAL_LANES:
            raise ProjectError("vocals go on Lead, Ad-libs or Vocalisms")
        dst = where.get("dst_bar", 1)
        if not 1 <= dst <= parent.bars:
            raise ProjectError(f"the song bar must be 1 to {parent.bars}")
        if mode == "song" and not self.separation.status()["ready"]:
            raise ProjectError(self.separation.status()["why"])
        name = path.stem.removeprefix("song_").removeprefix("vocal_")[:30]
        edit = {
            "kind": "import_vocals", "preset": "import_vocals", "label": f"Vocals from {name}",
            "start_bar": dst, "end_bar": parent.bars, "lanes": [lane], "prompt": "",
            "removed": [],
        }  # fmt: skip
        updated, [take] = self.studio._new_takes(
            song_id, parent, 1, edit, "processing",
            # new vocals are meant to be heard
            {"muted": [x for x in parent.muted if x not in VOCAL_LANES]},
        )  # fmt: skip
        self._runner.submit(
            self._run, song_id, parent, take, path, mode, lane, gain_db, replace, where
        )
        return updated

    def _run(
        self,
        song_id: str,
        parent: Take,
        take: Take,
        path: Path,
        mode: str,
        lane: str,
        gain_db: float,
        replace: bool,
        where: dict[str, Any],
    ) -> None:
        try:
            audio = load_audio(path)
            if mode == "song":
                stems = self.separation.separate(song_id, path, audio, SR, take.seed)
                if not stems.singing:
                    raise ProjectError("no clear singing was found in that file")
                audio = stems.vocals
            lanes, sr = self.studio._lane_audio(song_id, parent)
            n = len(lanes["drums"])
            clip, at, notes = place(to_stereo(audio, SR, sr), sr, parent.tempo, n, **where)
            clip = clip * 10 ** (gain_db / 20)
            empty = np.zeros((n, 2), dtype="float32")
            lanes[lane] = lay(lanes.get(lane, empty), clip, at, sr, replace)
            bars = [parent.tempo.bar_sample(b, n) for b in range(1, parent.bars + 1)]
            first = max(1, sum(1 for x in bars if x <= at))
            last = max(first, sum(1 for x in bars if x < at + len(clip)))
            what = {"start_bar": first, "end_bar": last, "notes": notes}
            self.studio._save(song_id, take, lanes, sr, {"edit": what, "notes": notes})
        except NotFound:
            return  # deleted while it worked
        except Exception as exc:  # noqa: BLE001
            log.exception("bringing in vocals failed for take %s", take.id)
            label = LANE_LABELS[lane]
            self.base._mark(
                song_id, take.id, status="failed", error=f"placing on {label} failed: {exc}"
            )
