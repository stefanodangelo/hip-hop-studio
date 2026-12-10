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

from .arrangement import LANES
from .projects import NotFound, ProjectError, ProjectStore, Song, Take
from .render import Rendered, read_lanes, render, render_key, write_flac

ASSET_EXTENSIONS = {".wav", ".flac", ".ogg", ".mp3", ".aiff", ".aif"}
MAX_ASSET_BYTES = 20 * 1024 * 1024
MAX_ASSET_SECONDS = 30.0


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
    def save_asset(self, song_id: str, filename: str, content: bytes) -> dict[str, object]:
        if len(content) > MAX_ASSET_BYTES:
            raise ProjectError("that file is over 20 MB")
        name = safe_asset_name(filename)
        folder = self.store.assets_dir(song_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(content)
        try:
            data, sr = read_audio_any(path)
        except ProjectError:
            path.unlink(missing_ok=True)
            raise
        if len(data) / sr > MAX_ASSET_SECONDS:
            path.unlink(missing_ok=True)
            raise ProjectError(f"tags are limited to {MAX_ASSET_SECONDS:g} seconds")
        return {"name": name, "duration_s": round(len(data) / sr, 2)}

    def list_assets(self, song_id: str) -> list[dict[str, object]]:
        folder = self.store.assets_dir(song_id)
        out = []
        for p in sorted(folder.glob("*")) if folder.is_dir() else []:
            if p.suffix.lower() in ASSET_EXTENSIONS:
                try:
                    data, sr = read_audio_any(p)
                    out.append({"name": p.name, "duration_s": round(len(data) / sr, 2)})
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
        return {k: Path(v) for k, v in take.lanes.items()}

    def _events(self, song: Song, take: Take):  # noqa: ANN202
        limit = (take.bars or 0) * 4
        return [e for e in song.arrangement.events if e.span_beats()[1] <= limit]

    def rendered(self, song: Song, take: Take) -> tuple[Rendered, int]:
        rel = self._check(take)
        paths = {k: self.store.resolve_file(song.id, str(v)) for k, v in rel.items()}
        for name in LANES:
            if not paths[name].is_file():
                raise NotFound("a lane file is missing from the project folder")
        lanes, sr = read_lanes(paths)
        assert take.bars is not None
        return render(
            lanes, self._events(song, take), take.bars, sr, self._load_assets(song, sr)
        ), sr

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
        key = render_key(events, take.bars or 0, True, [*paths.values(), *asset_files])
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
