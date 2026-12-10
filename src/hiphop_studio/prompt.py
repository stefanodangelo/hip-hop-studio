"""Turn a Brief into what the engine receives: caption, lyrics, BPM, key and length.

Deterministic on purpose. The first workflow let an LLM write the caption, so the same brief gave
different music per seed. Here the same brief always gives the same caption."""

from __future__ import annotations

from dataclasses import dataclass, field

from .arrangement import Arrangement
from .banned import filter_text, find_banned
from .brief import Brief
from .harmony import prompt_phrase
from .jobs import bar_seconds
from .phrases import (
    BACKBEAT_PHRASE,
    BASS_PHRASE,
    DEFAULT_ROOT,
    DRUM_TEXTURE,
    GENRE_PHRASE,
    HATS_PHRASE,
    INSTRUMENTS,
    PRESETS,
    PRODUCTION_PHRASE,
    SECTION_TAG,
    feel_phrase,
    groove_phrase,
    key_colour_phrase,
)

SKETCH_BARS = 16  # a sketch is 16 bars, whatever the loop length
INSTRUMENTAL_LYRICS = "[Instrumental]"


@dataclass(frozen=True)
class EnginePrompt:
    caption: str
    lyrics: str
    bpm: int
    key: str
    duration_s: float
    removed: list[str] = field(default_factory=list)  # banned words dropped from the free text


def key_for(brief: Brief) -> str:
    root = brief.key_root or DEFAULT_ROOT.get(brief.subgenre, "F")
    return f"{root} {'minor' if brief.is_minor else 'major'}"


def harmony_locked(brief: Brief) -> bool:
    """A sample is the harmony in sample mode, so the lock does not apply there."""
    return (
        brief.harmony.lock and brief.harmony.progression is not None and brief.sample.mode == "none"
    )


def harmony_phrase(brief: Brief) -> str:
    assert brief.harmony.progression
    return prompt_phrase(key_for(brief), brief.harmony.progression)


def instrument_phrases(brief: Brief) -> list[str]:
    out: list[str] = []
    for inst in brief.instruments:
        phrase = INSTRUMENTS[inst].for_subgenre(brief.subgenre)
        out.append(f"lead: {phrase}" if inst == brief.lead else f"backing: {phrase}")
    return out


def section_lyrics(arrangement: Arrangement) -> str:
    return "\n\n".join(SECTION_TAG[s.kind] for s in arrangement.sections)


def build_prompt(brief: Brief, arrangement: Arrangement | None = None) -> EnginePrompt:
    """A sketch (16 bars) without an arrangement; the whole song, section by section, with one."""
    notes, removed = filter_text(brief.notes, brief.subgenre) if brief.notes else ("", [])
    parts = [
        GENRE_PHRASE[brief.subgenre],
        feel_phrase(brief.bpm, brief.feel, brief.backbeat),
        key_colour_phrase(brief.key_colour, brief.subgenre),
        *([harmony_phrase(brief)] if harmony_locked(brief) else []),
        groove_phrase(brief.swing),
        BACKBEAT_PHRASE[brief.backbeat],
        *([DRUM_TEXTURE[brief.subgenre]] if brief.subgenre in DRUM_TEXTURE else []),
        *[HATS_PHRASE[h] for h in brief.hats],
        *[BASS_PHRASE[b] for b in brief.bass808],
        *instrument_phrases(brief),
        PRODUCTION_PHRASE[brief.subgenre],
        f"repeating {brief.loop_bars}-bar loop",
        *([notes] if notes else []),
        *(["clear song structure, energy lifts in the hook"] if arrangement else []),
        "instrumental, no vocals",
    ]
    caption = ", ".join(p for p in parts if p)
    leftover = find_banned(caption, brief.subgenre)
    if leftover:  # a table entry is wrong: fail loudly instead of sending it to the model
        raise ValueError(f"phrase tables produced banned words: {', '.join(leftover)}")
    bars = arrangement.total_bars if arrangement else SKETCH_BARS
    return EnginePrompt(
        caption=caption,
        lyrics=section_lyrics(arrangement) if arrangement else INSTRUMENTAL_LYRICS,
        bpm=brief.bpm,
        key=key_for(brief),
        duration_s=round(bars * bar_seconds(brief.bpm), 2),
        removed=removed,
    )


def preset_brief(subgenre: str) -> Brief:
    p = PRESETS[subgenre]
    return Brief(
        subgenre=subgenre,  # type: ignore[arg-type]
        bpm=p.bpm,
        feel=p.feel,  # type: ignore[arg-type]
        swing=p.swing,
        key_colour=p.key_colour,  # type: ignore[arg-type]
        key_root=p.key_root,  # type: ignore[arg-type]
        backbeat=p.backbeat,  # type: ignore[arg-type]
        hats=list(p.hats),  # type: ignore[arg-type]
        bass808=list(p.bass808),  # type: ignore[arg-type]
        instruments=list(p.instruments),
        lead=p.instruments[0] if p.instruments else None,
        loop_bars=p.loop_bars,  # type: ignore[arg-type]
    )
