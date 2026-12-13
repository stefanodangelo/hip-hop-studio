"""A picture of a take: lanes by bars, loudness as colour, with sections and events marked.

It is drawn from the numbers of `analysis.analyse_take` (the detailed form, with `bar_db`),
so what Claude sees is the same measurement as the text report, not a second analysis. Pillow
is an optional dependency (`pip install "hiphop-studio[mcp]"`); it is imported when first used."""

from __future__ import annotations

import io
from typing import Any

MIN_DB, MAX_DB = -60.0, -6.0
CELL_W_MAX, CELL_W_MIN = 28, 10
ROW_H = 26
LEFT = 92
TOP_STRIP = 30
BG, FG, MUTED = (18, 18, 22), (232, 232, 236), (140, 140, 150)
STATUS = {"ok": (96, 200, 120), "warn": (240, 170, 60), "unchecked": (130, 130, 140)}
SECTION = {
    "intro": (78, 98, 140), "verse": (92, 120, 96), "hook": (170, 110, 60),
    "bridge": (120, 90, 140), "outro": (78, 98, 140),
}  # fmt: skip


class OverviewUnavailable(RuntimeError):
    pass


def _pil() -> Any:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise OverviewUnavailable(
            'The overview image needs Pillow: pip install "hiphop-studio[mcp]" (or pillow).'
        ) from exc
    return Image, ImageDraw, ImageFont


def heat(db: float) -> tuple[int, int, int]:
    """Quiet is dark blue, loud is warm yellow; silence is almost the background."""
    x = max(0.0, min(1.0, (db - MIN_DB) / (MAX_DB - MIN_DB)))
    stops = [
        (0.0, (24, 26, 40)),
        (0.35, (40, 70, 130)),
        (0.7, (200, 90, 90)),
        (1.0, (255, 214, 90)),
    ]
    for (a, ca), (b, cb) in zip(stops, stops[1:], strict=False):
        if x <= b:
            t = (x - a) / (b - a)
            return tuple(round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))  # type: ignore[return-value]
    return stops[-1][1]


def render(report: dict[str, Any], title: str = "") -> bytes:
    """PNG bytes for a detailed analysis report (`bar_db` per lane)."""
    Image, ImageDraw, ImageFont = _pil()
    bars = int(report["bars"])
    lanes = [("mix", report["levels"]["mix"])] + [
        (name, lane) for name, lane in report["levels"].get("lane", {}).items()
    ]
    if any("bar_db" not in lane for _, lane in lanes):
        raise ValueError("The overview needs the detailed analysis (with bar_db per lane).")
    cell = max(CELL_W_MIN, min(CELL_W_MAX, 900 // max(bars, 1)))
    width = LEFT + bars * cell + 16
    events = report.get("events", [])
    height = TOP_STRIP + 22 + len(lanes) * ROW_H + 24 + max(len(events), 1) * 16 + 8
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=12)
    small = ImageFont.load_default(size=10)

    head = title or f"take {report.get('number', '')}"
    sub = f"{bars} bars, {report.get('bpm', '?')} bpm, {report.get('key') or 'key ?'}"
    d.text((10, 6), f"{head}   {sub}", fill=FG, font=font)

    def x_of(bar: float) -> float:
        return LEFT + (bar - 1) * cell

    y = TOP_STRIP
    for s in report.get("sections", []):
        x0, x1 = x_of(s["first_bar"]), x_of(s["last_bar"] + 1)
        d.rectangle([x0 + 1, y, x1 - 1, y + 16], fill=SECTION.get(s["kind"], (90, 90, 100)))
        d.text((x0 + 4, y + 2), s.get("name") or s["kind"], fill=FG, font=small)
    y += 22
    for name, lane in lanes:
        d.text((8, y + 6), (lane.get("label") or name)[:12], fill=FG, font=small)
        for i, db in enumerate(lane["bar_db"][:bars]):
            d.rectangle([x_of(i + 1), y, x_of(i + 2) - 2, y + ROW_H - 3], fill=heat(db))
        y += ROW_H
    ytop, ybot = TOP_STRIP + 22, y
    for bar in range(1, bars + 1):
        if bar == 1 or bar % 4 == 1 and cell >= 14 or bar % 8 == 1:
            d.text((x_of(bar), y + 2), str(bar), fill=MUTED, font=small)
    for s in report.get("sections", []):
        d.line(
            [x_of(s["first_bar"]), ytop - 2, x_of(s["first_bar"]), ybot], fill=(255, 255, 255, 60)
        )
    y += 20
    for e in events:
        colour = STATUS.get(e["status"], STATUS["unchecked"])
        x = x_of(e["bar"] + (e.get("beat", 1) - 1) / 4)
        d.polygon([(x, ytop - 4), (x - 4, ytop - 10), (x + 4, ytop - 10)], fill=colour)
        d.line([x, ytop, x, ybot], fill=colour, width=1)
        d.rectangle([LEFT - 12, y + 3, LEFT - 4, y + 11], fill=colour)
        d.text((LEFT, y), f"bar {e['bar']}: {e['label']}: {e['status']}", fill=FG, font=small)
        y += 16
    if not events:
        d.text((LEFT, y), "no events", fill=MUTED, font=small)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
