"""Render the arranged mix from a take's lanes and the arrangement's events.

Rendering is cheap (a few seconds of array maths), so it runs on every change instead of being
baked into the take: edit an event, hear it, and nothing is regenerated."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyloudnorm as pyln
import soundfile as sf

from .arrangement import Event, lane_label, order_lanes
from .fx import Timeline, apply_events
from .tempomap import TempoMap

TARGET_LUFS = -14.0
PEAK_CEILING_DB = -1.0


@dataclass
class Rendered:
    mix: np.ndarray
    lanes: dict[str, np.ndarray]
    report: dict[str, Any]


def loudness_gain_db(mix: np.ndarray, sr: int) -> tuple[float, float | None]:
    """Gain that brings the mix to the target loudness without passing the peak ceiling."""
    peak = float(np.max(np.abs(mix)))
    if peak < 1e-6 or len(mix) < sr // 2:
        return 0.0, None
    lufs = float(pyln.Meter(sr).integrated_loudness(mix.astype("float64")))
    if not np.isfinite(lufs):
        return 0.0, None
    want = TARGET_LUFS - lufs
    room = PEAK_CEILING_DB - 20 * np.log10(peak)
    return float(min(want, room)), lufs


def render(
    lanes: dict[str, np.ndarray],
    events: list[Event],
    bars: int,
    sr: int,
    assets: dict[str, np.ndarray] | None = None,
    normalise: bool = True,
    levels: dict[str, float] | None = None,
    tempo: TempoMap | None = None,
    muted: set[str] | None = None,
) -> Rendered:
    lanes = {k: v for k, v in lanes.items() if k not in (muted or set()) or k == "drums"}
    total = len(lanes["drums"])
    tl = Timeline(total, bars, sr, tempo)
    processed = apply_events(lanes, events, tl, assets)
    for lane, db in (levels or {}).items():  # the mixer: a level per lane, vocals most of all
        if lane in processed and db:
            processed[lane] = processed[lane] * 10 ** (db / 20)
    mix = sum(processed.values())
    gain_db, lufs = loudness_gain_db(mix, sr) if normalise else (0.0, None)
    if gain_db:
        g = 10 ** (gain_db / 20)
        processed = {k: v * g for k, v in processed.items()}
        mix = mix * g
    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    report = {
        "lufs_before": None if lufs is None else round(lufs, 1),
        "gain_db": round(gain_db, 2),
        "peak_db": round(20 * np.log10(peak), 1) if peak > 0 else None,
        "samples": total,
        "bars": bars,
    }
    return Rendered(
        mix.astype("float32"), {k: v.astype("float32") for k, v in processed.items()}, report
    )


def render_key(
    events: list[Event],
    bars: int,
    normalise: bool,
    lane_files: list[Path],
    levels: dict[str, float] | None = None,
    tempo: list[list[float]] | None = None,
    muted: list[str] | None = None,
) -> str:
    payload = {
        "muted": sorted(muted or []),
        "tempo": tempo,
        "levels": sorted((levels or {}).items()),
        "events": sorted((e.model_dump() for e in events), key=lambda d: d["id"]),
        "bars": bars,
        "normalise": normalise,
        "files": [(p.name, p.stat().st_mtime_ns) for p in lane_files if p.exists()],
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]  # noqa: S324


def read_lanes(paths: dict[str, Path]) -> tuple[dict[str, np.ndarray], int]:
    lanes: dict[str, np.ndarray] = {}
    sr = 0
    for name in order_lanes(paths):
        data, sr = sf.read(str(paths[name]), dtype="float32", always_2d=True)
        lanes[name] = data
    n = min(len(v) for v in lanes.values())
    return {k: v[:n] for k, v in lanes.items()}, sr


def write_flac(path: Path, audio: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), audio, sr, subtype="PCM_24", format="FLAC")


def stems_zip(rendered: Rendered, sr: int, song_json: str, stem_name: str) -> bytes:
    """Mix, every lane at the same length and start, and song.json, ready for a DAW."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:

        def add(name: str, audio: np.ndarray) -> None:
            b = io.BytesIO()
            sf.write(b, audio, sr, subtype="PCM_24", format="WAV")
            z.writestr(name, b.getvalue())

        add(f"{stem_name}-mix.wav", rendered.mix)
        for lane in order_lanes(rendered.lanes):
            safe = lane_label(lane).lower().replace(" + ", "-").replace(" ", "-")
            add(f"stems/{stem_name}-{safe}.wav", rendered.lanes[lane])
        z.writestr("song.json", song_json)
    return buf.getvalue()
