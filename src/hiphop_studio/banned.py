"""Banned-word filter. The first two R1 failures ("eerie", "super Mario") came from caption words
that pull the model toward music-box and game-soundtrack sounds. These lists are hypotheses to
tune by ear: add a word here when a take drifts, and the filter and tests pick it up."""

from __future__ import annotations

import re

# Words that drag the sound toward kids' music, game music or horror, in any subgenre.
GLOBAL_BANNED = (
    "chiptune", "8-bit", "8 bit", "16-bit", "video game", "videogame", "game music",
    "game soundtrack", "retro game", "arcade", "nintendo", "mario", "music box", "musicbox",
    "glockenspiel", "xylophone", "celesta", "toy piano", "toy", "nursery", "lullaby",
    "children", "childlike", "kids", "kid", "playful", "cheerful", "happy", "bouncy",
    "whimsical", "quirky", "cute", "jingle", "circus", "carnival", "polka", "fairy",
    "magical", "magic", "sparkling", "twinkling", "eerie", "creepy", "spooky", "horror",
    "haunted", "haunting", "ghostly",
)  # fmt: skip

# Extra words for the dark families (trap, drill, plugg, rage, phonk, melodic trap, west coast).
DARK_BANNED = (
    "swing", "swung", "swinging", "jazzy", "upbeat", "sunny", "uplifting", "bright",
)  # fmt: skip

DARK_FAMILY = {
    "trap", "drill_uk", "drill_ny", "plugg", "rage", "phonk", "melodic_trap", "west_coast",
}  # fmt: skip


def banned_for(subgenre: str) -> tuple[str, ...]:
    return GLOBAL_BANNED + DARK_BANNED if subgenre in DARK_FAMILY else GLOBAL_BANNED


def _pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    ordered = sorted(words, key=len, reverse=True)
    return re.compile(
        r"(?<![\w-])(?:" + "|".join(re.escape(w) for w in ordered) + r")(?![\w-])", re.I
    )


def find_banned(text: str, subgenre: str) -> list[str]:
    seen: list[str] = []
    for m in _pattern(banned_for(subgenre)).finditer(text):
        word = m.group(0).lower()
        if word not in seen:
            seen.append(word)
    return seen


def filter_text(text: str, subgenre: str) -> tuple[str, list[str]]:
    """Remove banned words from free text. Returns (clean text, removed words)."""
    removed = find_banned(text, subgenre)
    if not removed:
        return text.strip(), []
    clean = _pattern(banned_for(subgenre)).sub("", text)
    clean = re.sub(r"\s{2,}", " ", clean)
    clean = re.sub(r"\s+([,.;])", r"\1", clean)
    clean = re.sub(r"(?:,\s*){2,}", ", ", clean).strip(" ,;.")
    return clean, removed
