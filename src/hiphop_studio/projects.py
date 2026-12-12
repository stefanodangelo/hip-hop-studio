"""Project folders: one folder per song, with song.json and the audio next to it.

    data/projects/<id>/song.json
    data/projects/<id>/audio/take-<id>.flac
    data/projects/<id>/exports/...

song.json carries `format_version`. Later releases add fields (arrangement, lanes, undo history);
older songs keep opening because new fields have defaults."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .arrangement import Arrangement, default_arrangement
from .brief import Brief
from .features import RELEASE
from .tempomap import TempoMap

FORMAT_VERSION = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
TAKE_ID_RE = re.compile(r"^t[0-9a-f]{8}$")

TakeStatus = Literal["queued", "running", "processing", "ok", "failed"]
TakeKind = Literal["sketch", "song"]
Rating = Literal["keep", "discard"]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ProjectError(Exception):
    pass


class NotFound(ProjectError):
    pass


class Take(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    number: int  # 1, 2, 3 ... within the song, never reused
    seed: int
    status: TakeStatus = "queued"
    file: str | None = None  # relative to the project folder
    error: str | None = None
    seconds: float | None = None  # generation time
    duration_s: float | None = None  # audio length
    engine: str | None = None
    caption: str = ""
    key: str = ""
    bpm: int | None = None
    analysis: dict[str, Any] | None = None  # key check, audio sanity notes
    kind: TakeKind = "sketch"
    bars: int | None = None  # song takes: exact length, in bars
    structure: list[dict[str, Any]] | None = None  # song takes: the sections it was made for
    # song takes: the sections as they are in the audio, once fixed or rearranged in the Studio
    sections: list[dict[str, Any]] | None = None
    # song takes: the lead lyrics the vocals were made from, by section id, carried to later edits
    lyrics: dict[str, str] | None = None
    grid: dict[str, Any] | None = None  # song takes: what grid lock found and did
    split: dict[str, Any] | None = None  # song takes: how the lanes were made, and the leftover
    lanes: dict[str, str] | None = None  # song takes: lane name to file, relative to the project
    parent: str | None = None  # studio edits: the take this one was made from
    edit: dict[str, Any] | None = None  # studio edits: what was changed and how it went
    tempo_map: list[list[float]] | None = None  # song takes with a beat switch: [first bar, bpm]
    muted: list[str] = Field(default_factory=list)  # lanes left out of the mix and the exports
    rating: Rating | None = None
    created_at: str = Field(default_factory=now)

    @property
    def tempo(self) -> TempoMap:
        """Where the bars fall in time. One tempo unless a beat switch changed it."""
        assert self.bars and self.bpm
        return TempoMap.from_list(self.tempo_map, self.bpm, self.bars)


class Song(BaseModel):
    model_config = ConfigDict(extra="ignore")

    format_version: int = FORMAT_VERSION
    release: str = RELEASE  # the release that last saved this song
    id: str
    title: str
    created_at: str = Field(default_factory=now)
    updated_at: str = Field(default_factory=now)
    brief: Brief = Field(default_factory=Brief)
    source: Literal["brief", "import"] = "brief"  # "import": started from an audio file
    import_file: str | None = None  # the asset an imported song was made from
    arrangement: Arrangement = Field(default_factory=default_arrangement)
    takes: list[Take] = Field(default_factory=list)
    next_take_number: int = 1

    def take(self, take_id: str) -> Take:
        for t in self.takes:
            if t.id == take_id:
                return t
        raise NotFound(f"no take {take_id}")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40].strip("-") or "song"


class ProjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # -- paths -------------------------------------------------------------------------------
    def folder(self, song_id: str) -> Path:
        if not ID_RE.match(song_id):
            raise NotFound(f"no song {song_id!r}")
        return self.root / song_id

    def audio_dir(self, song_id: str) -> Path:
        return self.folder(song_id) / "audio"

    def exports_dir(self, song_id: str) -> Path:
        return self.folder(song_id) / "exports"

    def renders_dir(self, song_id: str) -> Path:
        return self.folder(song_id) / "renders"

    def assets_dir(self, song_id: str) -> Path:
        return self.folder(song_id) / "assets"

    def resolve_file(self, song_id: str, relative: str) -> Path:
        base = self.folder(song_id).resolve()
        path = (base / relative).resolve()
        if base not in path.parents:
            raise ProjectError("file path escapes the project folder")
        return path

    # -- read / write ------------------------------------------------------------------------
    def create(self, title: str, brief: Brief) -> Song:
        with self._lock:
            song_id = f"{slugify(title)}-{secrets.token_hex(3)}"
            song = Song(id=song_id, title=title.strip() or "Untitled beat", brief=brief)
            self.audio_dir(song_id).mkdir(parents=True)
            self._write(song)
            return song

    def load(self, song_id: str) -> Song:
        path = self.folder(song_id) / "song.json"
        with self._lock:
            try:
                return Song.model_validate_json(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise NotFound(f"no song {song_id!r}") from None

    def update(self, song_id: str, change: Callable[[Song], None]) -> Song:
        """Load, apply `change`, save: one atomic step per song, safe from worker threads."""
        with self._lock:
            song = self.load(song_id)
            change(song)
            song.updated_at = now()
            song.release = RELEASE
            self._write(song)
            return song

    def _write(self, song: Song) -> None:
        folder = self.folder(song.id)
        tmp = folder / "song.json.tmp"
        tmp.write_text(song.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, folder / "song.json")

    def list(self) -> list[Song]:
        songs: list[Song] = []
        for entry in sorted(self.root.iterdir()):
            if entry.is_dir() and (entry / "song.json").is_file():
                try:
                    songs.append(self.load(entry.name))
                except (ProjectError, ValueError, json.JSONDecodeError):
                    continue  # a damaged song must not hide the others
        return sorted(songs, key=lambda s: s.updated_at, reverse=True)

    def delete(self, song_id: str) -> None:
        """Move to data/trash instead of deleting, so a wrong click is recoverable."""
        with self._lock:
            src = self.folder(song_id)
            if not src.is_dir():
                raise NotFound(f"no song {song_id!r}")
            trash = self.root.parent / "trash"
            trash.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(trash / f"{song_id}-{secrets.token_hex(2)}"))

    def recover_interrupted(self) -> int:
        """Takes left queued or running by a crash or restart can never finish: mark them failed."""
        fixed = 0
        for song in self.list():
            stuck = [t for t in song.takes if t.status in ("queued", "running", "processing")]
            if not stuck:
                continue

            def mark(s: Song) -> None:
                for t in s.takes:
                    if t.status in ("queued", "running", "processing"):
                        t.status, t.error = "failed", "interrupted: the app was closed"

            self.update(song.id, mark)
            fixed += len(stuck)
        return fixed
