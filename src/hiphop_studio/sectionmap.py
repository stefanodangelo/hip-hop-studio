"""A song take's own section map: which bars are the intro, the verse, the hook.

A take is generated for the Arrange step's sections, but the engine does not always put a change
where it was asked (an intro can run 8 bars instead of 4), and the Studio can move sections
around. So a take may carry a map of its own, which the Studio edits. Each entry keeps the id of
the Arrange section it came from: that is how the vocal plan, lyrics and all, follows a section
when it moves. The Arrange step's sections stay the plan for the next song take."""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import ValidationError

from .arrangement import Arrangement, Section, SectionVocals, new_id
from .projects import ProjectError, Song, Take


def take_sections(song: Song, take: Take) -> list[dict[str, Any]]:
    """The take's sections in order, as {id, kind, bars, name}."""
    if take.sections:
        return [dict(x) for x in take.sections]
    arr = song.arrangement.sections
    plan = take.structure or [{"kind": s.kind, "bars": s.bars} for s in arr]
    # the take was made for the Arrange sections of its day; match them up by position
    same = len(plan) == len(arr)
    return [
        {
            "id": arr[i].id if same else f"sec{i + 1}",
            "kind": p["kind"],
            "bars": int(p["bars"]),
            "name": arr[i].name if same else "",
        }
        for i, p in enumerate(plan)
    ]


def take_arrangement(song: Song, take: Take) -> Arrangement:
    """The song's arrangement with the take's own sections, each carrying the vocal plan of the
    Arrange section it came from. Events and levels are the song's."""
    by_id = {s.id: s for s in song.arrangement.sections}
    sections = []
    for x in take_sections(song, take):
        src = by_id.get(x["id"])
        sections.append(
            Section(
                id=x["id"], kind=x["kind"], bars=x["bars"], name=x.get("name", ""),
                vocals=src.vocals if src else SectionVocals(),
            )
        )  # fmt: skip
    return song.arrangement.model_copy(update={"sections": sections})


def check_sections(raw: list[dict[str, Any]], total_bars: int) -> list[dict[str, Any]]:
    """A new section map from the screen. It must cover the song's bars exactly."""
    if not raw:
        raise ProjectError("a song needs at least one section")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, x in enumerate(raw, start=1):
        try:
            sec = Section(
                id=str(x.get("id") or new_id()), kind=x["kind"], bars=x["bars"],
                name=str(x.get("name") or "").strip(),
            )  # fmt: skip
        except (ValidationError, KeyError, TypeError):
            raise ProjectError(f"section {i} is not valid: pick a kind, 1 to 64 bars") from None
        sid = sec.id if sec.id not in seen else new_id()  # a split section gets an id of its own
        seen.add(sid)
        out.append({"id": sid, "kind": sec.kind, "bars": sec.bars, "name": sec.name})
    n = sum(x["bars"] for x in out)
    if n != total_bars:
        raise ProjectError(f"the sections add up to {n} bars, but the song has {total_bars}")
    return out


def first_bars(sections: list[dict[str, Any]]) -> list[int]:
    """The 1-based first bar of each section."""
    out, bar = [], 1
    for x in sections:
        out.append(bar)
        bar += x["bars"]
    return out


def joins_for(order: list[int]) -> list[int]:
    """Positions (in the new order) where a section follows one it did not follow before."""
    return [k for k in range(1, len(order)) if order[k] != order[k - 1] + 1]


def rearrange_audio(
    x: np.ndarray, spans: list[tuple[int, int]], order: list[int], fade: int
) -> np.ndarray:
    """The sections of `x` (sample ranges `spans`) in `order`: sections may repeat or be left
    out, so the result is as long as the sections it plays, plus whatever followed the last bar.

    Each join is a crossfade `2 * fade` samples long centred on the new bar line, made from the
    audio either side of the cut, as in `regions.splice`. Where a section still follows the one it
    followed before, the crossfade is between identical audio, so nothing changes there; outside
    the crossfades every sample is copied, not processed."""
    n = len(x)
    lengths = [b - a for a, b in spans]
    first = min(a for a, _b in spans)
    last = max(b for _a, b in spans)
    starts, pos = [], first
    for i in order:
        starts.append(pos)
        pos += lengths[i]
    out = np.zeros((pos + (n - last),) + x.shape[1:], dtype=x.dtype)
    out[:first] = x[:first]
    # the fade at each join, limited by the audio the pieces have on the far side of their cuts
    fades = [0] * len(order)
    for k in range(1, len(order)):
        a_in = spans[order[k]][0]
        b_out = spans[order[k - 1]][1]
        fades[k] = max(
            0, min(fade, a_in, n - b_out, lengths[order[k]] // 2, lengths[order[k - 1]] // 2)
        )
    for k, i in enumerate(order):
        a, b = spans[i]
        lo = fades[k]
        hi = fades[k + 1] if k + 1 < len(order) else 0
        piece = x[a - lo : b + hi].astype(np.float32, copy=True)
        t0 = starts[k] - lo
        if lo:
            t = np.linspace(0.0, np.pi / 2, 2 * lo, dtype="float32")
            piece[: 2 * lo] *= (np.sin(t) ** 2)[:, None]
        if hi:
            t = np.linspace(0.0, np.pi / 2, 2 * hi, dtype="float32")
            piece[len(piece) - 2 * hi :] *= (np.cos(t) ** 2)[:, None]
        out[t0 : t0 + len(piece)] += piece
    out[pos:] = x[last:]  # whatever follows the last bar (a tail of a few samples)
    return out
