"""Rendering a song take with the current arrangement, cached in the project folder."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from .arrangement import LANES, is_lane
from .projects import NotFound, ProjectError, ProjectStore, Song, Take
from .render import Rendered, read_lanes, render, render_key, write_flac

ASSET_EXTENSIONS = {".wav", ".flac", ".ogg", ".mp3", ".aiff", ".aif"}
MAX_ASSET_BYTES = 20 * 1024 * 1024
MAX_ASSET_SECONDS = 30.0
MAX_VOCAL_ASSET_BYTES = 80 * 1024 * 1024
MAX_VOCAL_ASSET_SECONDS = 300.0
VOCAL_PREFIX = "vocal_"  # uploaded lead vocals are kept apart from producer tags by name
SAMPLE_PREFIX = "sample_"  # R5: loops for sample mode, uploaded or generated
MAX_SAMPLE_ASSET_BYTES = 60 * 1024 * 1024
MAX_SAMPLE_ASSET_SECONDS = 240.0
SONG_PREFIX = "song_"  # whole songs: imports, and songs to take vocals from
MAX_SONG_ASSET_BYTES = 120 * 1024 * 1024
MAX_SONG_ASSET_SECONDS = 600.0
# size and length limits, and the name prefix, for each kind of upload
ASSET_LIMITS = {
    "tag": (MAX_ASSET_BYTES, MAX_ASSET_SECONDS, ""),
    "vocal": (MAX_VOCAL_ASSET_BYTES, MAX_VOCAL_ASSET_SECONDS, VOCAL_PREFIX),
    "sample": (MAX_SAMPLE_ASSET_BYTES, MAX_SAMPLE_ASSET_SECONDS, SAMPLE_PREFIX),
    "song": (MAX_SONG_ASSET_BYTES, MAX_SONG_ASSET_SECONDS, SONG_PREFIX),
}


def asset_kind(name: str) -> str:
    for kind, (_bytes, _seconds, prefix) in ASSET_LIMITS.items():
        if prefix and name.startswith(prefix):
            return kind
    return "tag"


def safe_asset_name(name: str) -> str:
    stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in Path(name).stem)[:60] or "tag"
    suffix = Path(name).suffix.lower()
    if suffix not in ASSET_EXTENSIONS:
        raise ProjectError(f"audio files only ({', '.join(sorted(ASSET_EXTENSIONS))})")
    return stem + suffix


def read_audio_any(path: Path) -> tuple[np.ndarray, int]:
    """Read with libsndfile, or through ffmpeg for formats it cannot open."""
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        return data, sr
    except (RuntimeError, sf.LibsndfileError):
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise ProjectError(
                "this audio format needs ffmpeg to be read; use WAV or FLAC"
            ) from None
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "x.wav"
            r = subprocess.run(  # noqa: S603
                [ffmpeg, "-y", "-loglevel", "error", "-i", str(path), str(out)],
                capture_output=True, text=True, check=False,
            )  # fmt: skip
            if r.returncode != 0:
                raise ProjectError("could not read that audio file") from None
            data, sr = sf.read(str(out), dtype="float32", always_2d=True)
            return data, sr


def to_stereo(data: np.ndarray, sr: int, target_sr: int) -> np.ndarray:
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    data = data[:, :2]
    if sr != target_sr:
        g = gcd(sr, target_sr)
        data = signal.resample_poly(data, target_sr // g, sr // g, axis=0).astype("float32")
    return data


class SongRenderer:
    def __init__(self, store: ProjectStore) -> None:
        self.store = store
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    # -- assets ------------------------------------------------------------------------------------
    def save_asset(
        self, song_id: str, filename: str, content: bytes, kind: str = "tag"
    ) -> dict[str, object]:
        big, limit, prefix = ASSET_LIMITS[kind]
        if len(content) > big:
            raise ProjectError(f"that file is over {big // (1024 * 1024)} MB")
        name = safe_asset_name(filename)
        if prefix and not name.startswith(prefix):
            name = prefix + name
        folder = self.store.assets_dir(song_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(content)
        try:
            data, sr = read_audio_any(path)
        except ProjectError:
            path.unlink(missing_ok=True)
            raise
        if len(data) / sr > limit:
            path.unlink(missing_ok=True)
            raise ProjectError(f"{kind} files are limited to {limit:g} seconds")
        return {"name": name, "duration_s": round(len(data) / sr, 2), "kind": kind}

    def list_assets(self, song_id: str) -> list[dict[str, object]]:
        folder = self.store.assets_dir(song_id)
        out = []
        for p in sorted(folder.glob("*")) if folder.is_dir() else []:
            if p.suffix.lower() in ASSET_EXTENSIONS:
                try:
                    try:  # the header is enough, and whole songs are slow to decode
                        seconds = sf.info(str(p)).duration
                    except (RuntimeError, sf.LibsndfileError):
                        data, sr = read_audio_any(p)
                        seconds = len(data) / sr
                    out.append(
                        {
                            "name": p.name,
                            "duration_s": round(seconds, 2),
                            "kind": asset_kind(p.name),
                        }
                    )
                except ProjectError:
                    continue
        return out

    def _load_assets(self, song: Song, sr: int) -> dict[str, np.ndarray]:
        assets: dict[str, np.ndarray] = {}
        for e in song.arrangement.events:
            if e.type == "producer_tag" and e.asset and e.asset not in assets:
                path = self.store.assets_dir(song.id) / safe_asset_name(e.asset)
                if path.is_file():
                    data, asr = read_audio_any(path)
                    assets[e.asset] = to_stereo(data, asr, sr)
        return assets

    # -- rendering ---------------------------------------------------------------------------------
    def _check(self, take: Take) -> dict[str, Path]:
        if (
            take.kind != "song"
            or take.status not in ("ok", "processing")
            or not take.lanes
            or not take.bars
        ):
            raise ProjectError("this take has no lanes to render")
        if any(name not in take.lanes for name in LANES):
            raise ProjectError("this take has no lanes to render")
        return {k: Path(v) for k, v in take.lanes.items() if is_lane(k)}

    def _events(self, song: Song, take: Take):  # noqa: ANN202
        limit = (take.bars or 0) * 4
        return [e for e in song.arrangement.events if e.span_beats()[1] <= limit]

    def rendered(self, song: Song, take: Take) -> tuple[Rendered, int]:
        rel = self._check(take)
        paths = {k: self.store.resolve_file(song.id, str(v)) for k, v in rel.items()}
        for name in paths:
            if not paths[name].is_file():
                raise NotFound("a lane file is missing from the project folder")
        lanes, sr = read_lanes(paths)
        assert take.bars is not None
        rendered = render(
            lanes,
            self._events(song, take),
            take.bars,
            sr,
            self._load_assets(song, sr),
            levels=song.arrangement.levels,
            tempo=take.tempo,
            muted=set(take.muted),
        )
        return rendered, sr

    def render_path(self, song: Song, take: Take) -> Path:
        """The rendered mix as FLAC, made now if the arrangement changed since the last one."""
        rel = self._check(take)
        paths = {k: self.store.resolve_file(song.id, str(v)) for k, v in rel.items()}
        events = self._events(song, take)
        asset_files = [
            self.store.assets_dir(song.id) / safe_asset_name(e.asset)
            for e in events
            if e.type == "producer_tag" and e.asset
        ]
        key = render_key(
            events,
            take.bars or 0,
            True,
            [*paths.values(), *asset_files],
            song.arrangement.levels,
            take.tempo_map,
            take.muted,
        )
        out_dir = self.store.renders_dir(song.id)
        out = out_dir / f"{take.id}-{key}.flac"
        with self._lock_for(f"{song.id}/{take.id}"):
            if out.is_file():
                return out
            rendered, sr = self.rendered(song, take)
            write_flac(out, rendered.mix, sr)
            for old in out_dir.glob(f"{take.id}-*.flac"):
                if old != out:
                    old.unlink(missing_ok=True)
        return out
