"""What can be measured about a take without listening to it.

An AI assistant cannot hear audio, so this module answers the questions that numbers can answer:
did every stop land on its bar, is a section silent, does anything clip, did an edit leave a jump
at its edges. It never says whether a take sounds good. That stays with the person listening.

Every level is in dBFS (RMS), per bar and per lane, measured on the arranged audio: the lanes
after events, mutes and lane levels are applied, exactly what the player and the export use."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import soundfile as sf

from .arrangement import BEATS_PER_BAR, EVENT_INFO, Event, lane_label, order_lanes
from .projects import ProjectError, ProjectStore, Song, Take
from .sectionmap import take_arrangement
from .songrender import SongRenderer
from .tempomap import TempoMap

SILENT_DB = -55.0  # a bar or lane quieter than this counts as silent
CLIP_DB = -0.1  # a peak above this clips
JUMP_DB = 6.0  # a level change between two neighbouring bars worth pointing out at an edit's edge
MUTE_DROP_DB = 20.0  # a muting event must take its lane this far below the bars next to it
HIGH_HZ = 1500.0  # a filter sweep is judged by the share of energy above this


def _db(x: float) -> float:
    return -120.0 if x <= 1e-6 else round(20 * math.log10(x), 1)


def _rms(x: np.ndarray) -> float:
    return 0.0 if x.size == 0 else float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def _peak(x: np.ndarray) -> float:
    return 0.0 if x.size == 0 else float(np.max(np.abs(x)))


def bar_rms(audio: np.ndarray, tempo: TempoMap) -> list[float]:
    """Linear RMS of every bar, following the tempo map."""
    n = len(audio)
    return [
        _rms(audio[tempo.bar_sample(bar, n) : tempo.bar_sample(bar + 1, n)])
        for bar in range(1, tempo.bars + 1)
    ]


def _beats(audio: np.ndarray, tempo: TempoMap, start: float, end: float) -> np.ndarray:
    n = len(audio)
    return audio[tempo.sample(tempo.beat_s(start), n) : tempo.sample(tempo.beat_s(end), n)]


def _inner(x: np.ndarray, share: float = 0.1) -> np.ndarray:
    """The middle of a span: fades at its edges are not what a stop is judged by."""
    cut = int(len(x) * share)
    return x[cut : len(x) - cut] if len(x) > 2 * cut else x


def _high_share(x: np.ndarray, sr: int) -> float | None:
    mono = x.mean(axis=1) if x.ndim == 2 else x
    if len(mono) < 256:
        return None
    spec = np.square(np.abs(np.fft.rfft(mono * np.hanning(len(mono)))))
    total = float(spec.sum())
    if total <= 0:
        return None
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    return float(spec[freqs >= HIGH_HZ].sum() / total)


def _reference_span(a: float, b: float, total_beats: float) -> tuple[float, float] | None:
    """The stretch of the same length just before the event, or just after it at the very start."""
    length = b - a
    if a - length >= 0:
        return a - length, a
    if b + length <= total_beats:
        return b, b + length
    return None


def _event_result(e: Event, status: str, note: str, **extra: Any) -> dict[str, Any]:
    out = {
        "id": e.id,
        "type": e.type,
        "label": EVENT_INFO[e.type]["label"],
        "bar": e.bar,
        "beat": e.beat,
        "status": status,  # ok: measured as expected, warn: not as expected, unchecked: not measured
        "note": note,
    }
    out.update(extra)
    return out


def _check_mute(
    e: Event, lane_names: list[str], lanes: dict[str, np.ndarray], tempo: TempoMap, need_db: float
) -> dict[str, Any]:
    a, b = e.span_beats()
    ref = _reference_span(a, b, tempo.bars * BEATS_PER_BAR)
    per_lane: dict[str, dict[str, float | None]] = {}
    verdicts: list[str] = []
    for name in lane_names:
        audio = lanes.get(name)
        if audio is None:
            continue
        measured = _db(_rms(_inner(_beats(audio, tempo, a, b))))
        reference = _db(_rms(_beats(audio, tempo, *ref))) if ref else None
        per_lane[name] = {"measured_db": measured, "reference_db": reference}
        if reference is None or reference < SILENT_DB:
            verdicts.append("unchecked")
        elif measured <= reference - need_db or measured <= -60.0:
            verdicts.append("ok")
        else:
            verdicts.append("warn")
    if not per_lane:
        return _event_result(e, "unchecked", "none of its lanes exist in this take")
    if "warn" in verdicts:
        bad = [n for n, v in zip(per_lane, verdicts, strict=True) if v == "warn"]
        note = "still audible in " + ", ".join(lane_label(n) for n in bad)
        return _event_result(e, "warn", note, lanes=per_lane)
    if "ok" in verdicts:
        return _event_result(e, "ok", "silent on its bar", lanes=per_lane)
    return _event_result(
        e,
        "unchecked",
        "the lane was already silent around it, so nothing to compare",
        lanes=per_lane,
    )


def _check_filter(e: Event, music: np.ndarray | None, tempo: TempoMap, sr: int) -> dict[str, Any]:
    if music is None:
        return _event_result(e, "unchecked", "no music lane in this take")
    a, b = e.span_beats()
    first = _high_share(_beats(music, tempo, a, a + BEATS_PER_BAR), sr)
    last = _high_share(_beats(music, tempo, b - BEATS_PER_BAR, b), sr)
    if first is None or last is None:
        return _event_result(e, "unchecked", "the music lane is silent there")
    if max(first, last) < 0.005:
        return _event_result(
            e, "unchecked", f"the music has no energy above {HIGH_HZ:g} Hz to open or close"
        )
    opens = e.direction != "out"
    moved = (last - first) if opens else (first - last)
    detail = {"high_share_first_bar": round(first, 3), "high_share_last_bar": round(last, 3)}
    if moved > 0.02:
        return _event_result(e, "ok", "the high end " + ("opens" if opens else "closes"), **detail)
    return _event_result(
        e, "warn", "the high end does not " + ("open" if opens else "close"), **detail
    )


def check_events(
    events: list[Event], lanes: dict[str, np.ndarray], tempo: TempoMap, sr: int
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for e in sorted(events, key=lambda x: (x.bar, x.beat)):
        if e.type == "beat_stop":
            out.append(_check_mute(e, list(e.stems), lanes, tempo, MUTE_DROP_DB))
        elif e.type == "drop_out" and not e.keep_808:
            out.append(_check_mute(e, ["drums"], lanes, tempo, MUTE_DROP_DB))
        elif e.type == "only_808":
            out.append(_check_mute(e, ["music"], lanes, tempo, MUTE_DROP_DB))
        elif e.type == "filter":
            out.append(_check_filter(e, lanes.get("music"), tempo, sr))
        else:
            out.append(_event_result(e, "unchecked", "this event type is not measured"))
    return out


def _intended_silence(
    events: list[Event], lanes: dict[str, np.ndarray], tempo: TempoMap
) -> set[int]:
    """Bars a beat stop silences on purpose, because it covers every lane the take has."""
    out: set[int] = set()
    for e in events:
        if e.type != "beat_stop" or not set(lanes) <= set(e.stems):
            continue
        a, b = e.span_beats()
        for bar in range(1, tempo.bars + 1):
            if (bar - 1) * BEATS_PER_BAR >= a and bar * BEATS_PER_BAR <= b:
                out.add(bar)
    return out


def _seams(take: Take, levels_db: dict[str, list[float]]) -> list[dict[str, Any]]:
    """Level jumps between the bars on each side of an edit's edges, on the lanes it changed."""
    edit = take.edit or {}
    if edit.get("kind") not in ("repaint", "copy") or "start_bar" not in edit:
        return []
    start, end = int(edit["start_bar"]), int(edit["end_bar"])
    out: list[dict[str, Any]] = []
    for lane in edit.get("lanes") or []:
        bars = levels_db.get(lane)
        if not bars:
            continue
        for left, right in ((start - 1, start), (end, end + 1)):  # 1-based bar pairs
            if left < 1 or right > len(bars):
                continue
            a, b = bars[left - 1], bars[right - 1]
            if min(a, b) < SILENT_DB:
                continue
            jump = round(b - a, 1)
            if abs(jump) >= JUMP_DB:
                out.append({"lane": lane, "between_bars": [left, right], "jump_db": jump})
    return out


def _section_levels(arrangement: Any, bar_lin: dict[str, list[float]]) -> list[dict[str, Any]]:
    out = []
    for section, first, last in arrangement.section_ranges():
        levels = {}
        for lane, bars in bar_lin.items():
            chunk = bars[first - 1 : last]
            levels[lane] = (
                _db(math.sqrt(sum(x * x for x in chunk) / len(chunk))) if chunk else -120.0
            )
        out.append(
            {
                "id": section.id,
                "kind": section.kind,
                "name": section.name,
                "first_bar": first,
                "last_bar": last,
                "level_db": levels,
            }
        )
    return out


def _runs(bars: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for bar in bars:
        if runs and runs[-1][1] == bar - 1:
            runs[-1] = (runs[-1][0], bar)
        else:
            runs.append((bar, bar))
    return runs


def _span_text(first: int, last: int) -> str:
    return f"bar {first}" if first == last else f"bars {first} to {last}"


def analyse_take(
    store: ProjectStore, renderer: SongRenderer, song: Song, take: Take
) -> dict[str, Any]:
    """Measurements for one finished take. Song takes are measured lane by lane after the
    arrangement is applied; sketches only have their mix."""
    if take.status != "ok" or not take.file:
        raise ProjectError("this take has no audio yet")
    events: list[dict[str, Any]] = []
    render_report: dict[str, Any] | None = None
    if take.kind == "song":
        rendered, sr = renderer.rendered(song, take)
        lanes = {k: rendered.lanes[k] for k in order_lanes(rendered.lanes)}
        mix = rendered.mix
        tempo = take.tempo
        arrangement = take_arrangement(song, take)
        render_report = rendered.report
        total = tempo.bars * BEATS_PER_BAR
        in_song = [e for e in song.arrangement.events if e.span_beats()[1] <= total]
        events = check_events(in_song, lanes, tempo, sr)
    else:
        path = store.resolve_file(song.id, take.file)
        mix, sr = sf.read(str(path), dtype="float32", always_2d=True)
        bpm = take.bpm or 120
        bars = max(1, round(len(mix) / sr * bpm / 240))
        tempo = TempoMap.uniform(bpm, bars)
        lanes = {}
        arrangement = None

    named = {"mix": mix, **lanes}
    bar_lin = {name: bar_rms(audio, tempo) for name, audio in named.items()}
    bar_db = {name: [_db(x) for x in values] for name, values in bar_lin.items()}
    lane_report = {
        name: {
            "label": "Mix" if name == "mix" else lane_label(name),
            "rms_db": _db(_rms(audio)),
            "peak_db": _db(_peak(audio)),
            "bar_db": bar_db[name],
        }
        for name, audio in named.items()
    }

    findings: list[str] = []
    mix_info = lane_report["mix"]
    if mix_info["rms_db"] < -60.0:
        findings.append(f"the mix is near-silent (RMS {mix_info['rms_db']} dBFS)")
    if mix_info["peak_db"] >= CLIP_DB:
        findings.append(f"the mix clips (peak {mix_info['peak_db']} dBFS)")
    for name, info in lane_report.items():
        if name != "mix" and info["peak_db"] >= CLIP_DB:
            findings.append(f"{info['label']} clips (peak {info['peak_db']} dBFS)")
    wanted = _intended_silence(song.arrangement.events if take.kind == "song" else [], lanes, tempo)
    silent = [i + 1 for i, v in enumerate(bar_db["mix"]) if v < SILENT_DB and (i + 1) not in wanted]
    for first, last in _runs(silent):
        findings.append(f"the mix is silent in {_span_text(first, last)}")
    for ev in events:
        if ev["status"] == "warn":
            findings.append(f"{ev['label']} at bar {ev['bar']}: {ev['note']}")

    seams = _seams(take, bar_db)
    for s in seams:
        a, b = s["between_bars"]
        findings.append(
            f"{lane_label(s['lane'])} jumps {s['jump_db']:+g} dB between bars {a} and {b}, "
            "at the edge of the edit"
        )

    split = take.split or {}
    if split.get("leftover_pct", 0) and float(split["leftover_pct"]) > 2.0:
        findings.append(
            f"the lane split leaves {split['leftover_pct']}% of the mix unexplained: "
            "the lanes may not add up to the mix"
        )
    key_check = (take.analysis or {}).get("key_check")

    return {
        "take": take.id,
        "number": take.number,
        "kind": take.kind,
        "bars": tempo.bars,
        "bpm": take.bpm,
        "key": take.key,
        "duration_s": round(len(mix) / sr, 2),
        "levels": lane_report,
        "sections": _section_levels(arrangement, bar_lin) if arrangement else [],
        "events": events,
        "seams": seams,
        "split": take.split,
        "grid": take.grid,
        "key_check": key_check,
        "render": render_report,
        "findings": findings,
        "note": "Measured, not heard: a clean report does not mean the take sounds good.",
    }
