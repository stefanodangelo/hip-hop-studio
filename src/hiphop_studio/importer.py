"""Start a song from an audio file instead of a brief, landing on Edit.

The bar grid has to be right before anything else is, so it happens in two steps: the file is
analysed (tempo, first bar, key) and you confirm or correct that by ear, then it is imported:

  1. Snap the tempo to a whole BPM, stretching only when the file is really off one.
  2. Keep what comes before the first downbeat, in a bar of its own, and pad the end to a bar.
  3. Separate the vocals onto the Lead lane and split the rest into Drums + 808 and Music.
  4. Guess the sections and save one song take."""

from __future__ import annotations

import io
import logging
import math
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from .arrangement import MAX_TOTAL_BARS, Arrangement, Section
from .brief import Brief
from .gridlock import DRIFT_WARN_S, estimate_grid, stretch
from .keycheck import chromagram, estimate_from_chroma
from .phrases import SUBGENRE_LABELS
from .projects import NotFound, ProjectError, Song, Take
from .prompt import build_prompt, preset_brief
from .samples import beat_phase, downbeat_offset, estimate_tempo, onset_envelope
from .sectionguess import guess_sections
from .separate import Separation
from .songrender import read_audio_any, safe_asset_name, to_stereo
from .stems import split_drums_music
from .studio import StudioService

log = logging.getLogger(__name__)

SR = 44100  # imports are worked on at this rate
ENGINE = "import"
BPM_RANGE = (60.0, 200.0)  # what a Brief can hold
# stretch to a whole BPM only if not doing so would put the last bar line this far out. A
# percentage would not do: 0.15% is 360 ms by the end of a four-minute song.
SNAP_DRIFT_S = 0.05
TRIM_LEAD_S = 0.05  # a shorter lead-in is cut off; a longer one is kept in a bar of its own
QUIET = 0.001  # trailing audio under this is silence
TAIL_S = 0.1  # this much past a bar line does not earn another bar
MIN_BARS = 4
PREVIEW_BARS = 16
PREVIEW_SR = 22050


def load_audio(path: Path) -> np.ndarray:
    """Any supported file as stereo float32 at the working rate."""
    data, sr = read_audio_any(path)
    return to_stereo(data, sr, SR)


def audio_seconds(path: Path) -> float:
    try:
        return float(sf.info(str(path)).duration)
    except (RuntimeError, sf.LibsndfileError):
        data, sr = read_audio_any(path)
        return len(data) / sr


def detect_key(audio: np.ndarray) -> tuple[str, float]:
    """The key from a stretch out of the middle: intros are often only drums."""
    mono = audio.mean(axis=1)
    start = len(mono) // 4 if len(mono) > 60 * SR else 0
    est = estimate_from_chroma(chromagram(mono[start:], SR, max_seconds=45.0))
    return est.name, max(0.0, float(est.confidence))


def analyse_audio(audio: np.ndarray, bpm_hint: float | None = None) -> dict[str, Any]:
    """Tempo, first bar line and key. With `bpm_hint` (your correction) the first bar is found
    for that tempo."""
    mono = audio.mean(axis=1)
    env, fps = onset_envelope(mono, SR)
    bpm, confidence = estimate_tempo(env, fps)
    if bpm_hint:
        bpm = float(bpm_hint)
    bpm = bpm if bpm > 0 else 90.0
    while bpm < BPM_RANGE[0]:
        bpm *= 2
    while bpm > BPM_RANGE[1]:
        bpm /= 2
    info = estimate_grid(mono, SR, bpm)
    first = None
    if info.locked and info.est_bpm:
        if not bpm_hint or abs(info.est_bpm - bpm_hint) / bpm_hint < 0.01:
            bpm, first = info.est_bpm, info.offset_s
            confidence = max(confidence, info.confidence)
    if first is None:
        phase = beat_phase(env, fps, bpm)
        first = downbeat_offset(env, fps, bpm, phase) + 512 / SR
    bar = 240.0 / bpm
    first %= bar
    if bar - first < TRIM_LEAD_S:
        first = 0.0
    # sound from the very first sample with a beat found right there: there is no lead-in
    if first < TRIM_LEAD_S and float(np.abs(audio[: int(0.01 * SR)]).max(initial=0.0)) > 0.02:
        first = 0.0
    key, key_confidence = detect_key(audio)
    notes = []
    if info.drift_ms > DRIFT_WARN_S * 1000:
        notes.append(
            f"the tempo drifts about {info.drift_ms:.0f} ms between the halves of the song, so "
            "the bar lines may sit a little off in one half"
        )
    return {
        "bpm": round(float(bpm), 2),
        "bpm_confidence": round(float(confidence), 2),
        "first_beat_s": round(float(first), 3),
        "key": key,
        "key_confidence": round(key_confidence, 2),
        "duration_s": round(len(audio) / SR, 2),
        "bars": max(0, math.ceil((len(audio) / SR - first) * bpm / 240.0 - 0.05)),
        "drift_ms": round(float(info.drift_ms), 1),
        "notes": notes,
    }


@dataclass
class Grid:
    """How a file is moved onto a whole-BPM bar grid. The same moves apply to its stems."""

    bpm: int
    factor: float  # tempo change, 1 = none
    cut: int  # samples cut from the front (after the tempo change)
    pad: int  # samples of silence added to the front
    lead_bars: int
    bars: int
    total: int

    def apply(self, audio: np.ndarray) -> np.ndarray:
        x = audio
        if self.factor != 1.0:
            x = stretch(x, SR, self.factor, [])
        x = x[self.cut :]
        if self.pad:
            x = np.concatenate([np.zeros((self.pad, x.shape[1]), dtype="float32"), x])
        if len(x) >= self.total:
            out = x[: self.total].copy()
            n = int(SR * 0.01)
            if len(x) > self.total:
                out[-n:] *= np.linspace(1.0, 0.0, n, dtype="float32")[:, None]
            return out.astype("float32")
        tail = np.zeros((self.total - len(x), x.shape[1]), dtype="float32")
        return np.concatenate([x, tail]).astype("float32")


def plan_grid(audio: np.ndarray, bpm: float, first_beat_s: float) -> tuple[Grid, list[str]]:
    target = int(round(bpm))
    factor = target / bpm
    notes: list[str] = []
    if abs(factor - 1.0) * len(audio) / SR <= SNAP_DRIFT_S:
        factor = 1.0
    else:
        notes.append(
            f"the file is at {bpm:g} BPM: it was stretched {abs(factor - 1) * 100:.1f}% to {target}"
        )
    bar = 240.0 / target * SR
    lead = int(round(first_beat_s / factor * SR))
    cut = pad = lead_bars = 0
    if first_beat_s < TRIM_LEAD_S:
        cut = lead
    else:
        lead_bars = max(1, math.ceil((lead - 1) / bar))
        pad = int(round(lead_bars * bar)) - lead
        where = f"bars 1–{lead_bars}" if lead_bars > 1 else "bar 1"
        notes.append(
            f"what comes before the first downbeat is in {where}, so the beat starts on "
            f"bar {lead_bars + 1}"
        )
    loud = np.nonzero(np.abs(audio).max(axis=1) > QUIET)[0]
    end = (loud[-1] + 1 if len(loud) else len(audio)) / factor - cut + pad
    bars = max(1, math.ceil((end - TAIL_S * SR) / bar))
    if bars > MAX_TOTAL_BARS:
        raise ProjectError(
            f"that is {bars} bars at {target} BPM; songs go up to {MAX_TOTAL_BARS} bars"
        )
    if bars < MIN_BARS:
        raise ProjectError(f"that is under {MIN_BARS} bars at {target} BPM: too short to edit")
    return Grid(target, factor, cut, pad, lead_bars, bars, int(round(bars * bar))), notes


class ImportService:
    def __init__(self, studio: StudioService, separation: Separation) -> None:
        self.studio = studio
        self.base = studio.base
        self.store = studio.store
        self.renderer = studio.renderer
        self.separation = separation
        self._runner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="import")

    def close(self) -> None:
        self._runner.shutdown(wait=False, cancel_futures=True)

    # -- the steps the screen takes ----------------------------------------------------------------
    def create(self, title: str, subgenre: str, filename: str, content: bytes) -> dict[str, Any]:
        """A new song made to hold an imported file. Nothing is left behind if the file is bad."""
        stem = Path(filename).stem.replace("_", " ").strip()
        title = (title.strip() or stem or f"{SUBGENRE_LABELS[subgenre]} song")[:80]
        song = self.store.create(title, preset_brief(subgenre))
        try:
            asset = self.renderer.save_asset(song.id, filename, content, "song")
        except ProjectError:
            shutil.rmtree(self.store.folder(song.id), ignore_errors=True)
            raise

        def mark(s: Song) -> None:
            s.source, s.import_file = "import", str(asset["name"])

        return {"song": self.store.update(song.id, mark), "file": asset["name"]}

    def _file(self, song_id: str, name: str) -> Path:
        self.store.load(song_id)
        path = self.store.assets_dir(song_id) / safe_asset_name(name)
        if not path.is_file():
            raise NotFound(f"{name!r} has not been uploaded")
        return path

    def analysis(self, song_id: str, name: str, bpm: float | None = None) -> dict[str, Any]:
        return analyse_audio(load_audio(self._file(song_id, name)), bpm)

    def preview(self, song_id: str, name: str, bpm: float, first_beat_s: float) -> bytes:
        """The start of the file with a click on every beat of the grid, so you can hear whether
        it is right. The downbeat clicks higher."""
        audio = load_audio(self._file(song_id, name))
        beat = 60.0 / bpm
        end = min(len(audio), int((first_beat_s + PREVIEW_BARS * 4 * beat) * SR))
        mix = 0.7 * audio[:end]
        t = np.arange(int(0.03 * SR)) / SR
        for k in range(PREVIEW_BARS * 4):
            i = int((first_beat_s + k * beat) * SR)
            if i >= end:
                break
            down = k % 4 == 0
            click = (0.5 if down else 0.3) * np.sin(2 * np.pi * (1760 if down else 1175) * t)
            click = (click * np.exp(-t * 120)).astype("float32")
            m = min(len(click), end - i)
            mix[i : i + m] += click[:m, None]
        small = signal.resample_poly(mix, 1, SR // PREVIEW_SR, axis=0)
        buf = io.BytesIO()
        sf.write(buf, np.clip(small, -1.0, 1.0), PREVIEW_SR, subtype="PCM_16", format="WAV")
        return buf.getvalue()

    def start(self, song_id: str, name: str, bpm: float, first_beat_s: float) -> Song:
        path = self._file(song_id, name)
        if not BPM_RANGE[0] <= bpm <= BPM_RANGE[1]:
            raise ProjectError(f"the tempo must be {BPM_RANGE[0]:g} to {BPM_RANGE[1]:g} BPM")
        seconds = audio_seconds(path)
        if not 0 <= first_beat_s < seconds:
            raise ProjectError("the first bar must be inside the file")
        bars = (seconds - first_beat_s) * bpm / 240.0
        if bars > MAX_TOTAL_BARS + 1:
            raise ProjectError(
                f"that is about {bars:.0f} bars; songs go up to {MAX_TOTAL_BARS} bars"
            )
        created: list[Take] = []

        def add(s: Song) -> None:
            if any(t.engine == ENGINE and t.status != "failed" for t in s.takes):
                raise ProjectError("this song has already been imported")
            n = s.next_take_number
            s.next_take_number += 1
            take = Take(
                id=f"t{n:08x}", number=n, seed=s.brief.seed + n - 1, engine=ENGINE, kind="song",
                status="processing", bpm=int(round(bpm)),
            )  # fmt: skip
            s.takes.append(take)
            s.source, s.import_file = "import", path.name
            created.append(take)

        song = self.store.update(song_id, add)
        self._runner.submit(self._run, song_id, created[0], path, bpm, first_beat_s)
        return song

    # -- the work ----------------------------------------------------------------------------------
    def _run(self, song_id: str, take: Take, path: Path, bpm: float, first_beat_s: float) -> None:
        try:
            self._import(song_id, take, path, bpm, first_beat_s)
        except NotFound:
            return  # deleted while it worked
        except Exception as exc:  # noqa: BLE001
            log.exception("import failed for %s", song_id)
            self.base._mark(song_id, take.id, status="failed", error=f"import failed: {exc}")

    def _import(
        self, song_id: str, take: Take, path: Path, bpm: float, first_beat_s: float
    ) -> None:
        audio = load_audio(path)
        grid, notes = plan_grid(audio, bpm, first_beat_s)
        vocals, info = None, {"method": "none", "vocal_fit_pct": None}
        status = self.separation.status()
        if status["ready"]:
            try:
                stems = self.separation.separate(song_id, path, audio, SR, take.seed)
                info = {"method": stems.method, "vocal_fit_pct": stems.fit_pct}
                if stems.singing:
                    vocals = grid.apply(stems.vocals)
                else:
                    notes.append("no clear singing was found, so everything is on the beat lanes")
            except Exception as exc:  # noqa: BLE001 - the song is still worth importing
                log.warning("separation failed for %s: %s", song_id, exc)
                notes.append(f"the vocals could not be separated, so they stay in the beat: {exc}")
        else:
            notes.append(f"the vocals were not separated: {status['why']}")
        mix = grid.apply(audio)
        beat = mix if vocals is None else (mix - vocals).astype("float32")
        split = split_drums_music(beat, SR)
        lanes = {"drums": split.drums, "music": split.music}
        if vocals is not None:
            lanes["lead"] = vocals
        sections = guess_sections(mix, SR, grid.bars, grid.lead_bars)
        key, _confidence = detect_key(beat)
        root, mode = key.split()

        def plan(s: Song) -> None:
            fields = s.brief.model_dump()
            fields.update(
                bpm=grid.bpm, key_root=root,
                key_colour="dark_minor" if mode == "minor" else "soulful_major",
                harmony={"lock": False, "progression": None},
            )  # fmt: skip
            if vocals is not None:  # the ad-lib presets need the layer switched on
                fields["vocals"] = {**fields["vocals"], "layers": ["lead", "adlibs"]}
            s.brief = Brief.model_validate(fields)
            # the same ids as the take's sections, so the vocal plan has somewhere to live
            s.arrangement = Arrangement(
                sections=[Section(id=x["id"], kind=x["kind"], bars=x["bars"]) for x in sections]
            )

        song = self.store.update(song_id, plan)
        method = f"vocals by {info['method']}, beat by hpss" if vocals is not None else "hpss"
        fields = {
            "bars": grid.bars, "bpm": grid.bpm, "key": key,
            "caption": build_prompt(song.brief).caption, "sections": sections,
            "structure": [{"kind": x["kind"], "bars": x["bars"]} for x in sections],
            "split": {**split.to_dict(), "method": method, "warnings": []},
        }  # fmt: skip
        self.base._mark(song_id, take.id, **fields)
        analysis = {
            "import": {
                "file": path.name, "detected_bpm": bpm, "stretch": round(grid.factor, 5),
                "first_beat_s": first_beat_s, "lead_bars": grid.lead_bars,
                "separation": info["method"], "vocal_fit_pct": info["vocal_fit_pct"],
                "vocals": vocals is not None,
            },
            "notes": notes,
        }  # fmt: skip
        self.studio._save(song_id, take.model_copy(update=fields), lanes, SR, analysis)
