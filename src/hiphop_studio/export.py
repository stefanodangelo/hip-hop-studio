"""Mix export: a take as WAV (24-bit), FLAC or MP3. Conversions are cached in the project."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import soundfile as sf

FORMATS = ("wav", "flac", "mp3")


class ExportUnavailable(Exception):
    pass


def export_take(source: Path, fmt: str, dest_dir: Path, stem: str) -> Path:
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {', '.join(FORMATS)}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{stem}.{fmt}"
    if dest.is_file() and dest.stat().st_mtime >= source.stat().st_mtime:
        return dest
    if fmt == "flac" and source.suffix.lower() == ".flac":
        shutil.copyfile(source, dest)
    elif fmt in ("wav", "flac"):
        data, sr = sf.read(str(source), dtype="float32", always_2d=True)
        sf.write(str(dest), data, sr, subtype="PCM_24")
    else:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise ExportUnavailable(
                "MP3 export needs ffmpeg on PATH. WAV and FLAC work without it."
            )
        result = subprocess.run(  # noqa: S603
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(source),
             "-codec:a", "libmp3lame", "-q:a", "2", str(dest)],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if result.returncode != 0:
            dest.unlink(missing_ok=True)
            raise ExportUnavailable(f"ffmpeg failed: {result.stderr.strip()[:300]}")
    return dest
