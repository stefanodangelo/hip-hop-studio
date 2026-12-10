"""Optional harmony lock (R6).

The Brief's key colour is a mood, not a chord choice. The lock is for the producer who knows the
progression they want: pick one and its chord names go into the prompt for the whole song.
The list is ranked for darkness, not smoothness: the dark, unresolved progressions come first and
the smooth pop ones come last. The text prompt only nudges the model, so the lock is a strong
suggestion. The Harmony Check says afterwards whether the result still sounds minor."""

from __future__ import annotations

from dataclasses import dataclass

from .keycheck import NOTES

# (semitones above the key root, chord quality) for each Roman numeral used below.
DEGREES: dict[str, tuple[int, str]] = {
    "i": (0, "m"), "bII": (1, ""), "bIII": (3, ""), "iv": (5, "m"), "v": (7, "m"), "V": (7, ""),
    "bVI": (8, ""), "bVII": (10, ""), "VII": (11, ""),
    "I": (0, ""), "ii": (2, "m"), "iii": (4, "m"), "IV": (5, ""), "vi": (9, "m"),
}  # fmt: skip

FLAT_MINOR_ROOTS = {"C", "D", "F", "G", "A#", "D#", "G#"}
FLAT_MAJOR_ROOTS = {"F", "A#", "D#", "G#"}
FLAT_NAMES = {"A#": "Bb", "C#": "Db", "D#": "Eb", "F#": "Gb", "G#": "Ab"}


@dataclass(frozen=True)
class Progression:
    id: str
    mode: str  # "minor" or "major"
    numerals: tuple[str, ...]
    dark: int  # 1 (smooth, bright) to 10 (dark, unresolved)
    label: str

    @property
    def roman(self) -> str:
        return " - ".join(self.numerals)


PROGRESSIONS: tuple[Progression, ...] = (
    Progression("phrygian_vamp", "minor", ("i", "bII", "i", "bII"), 10, "Phrygian vamp: the cold half-step drop"),
    Progression("phrygian_fall", "minor", ("i", "bII", "bVII", "i"), 9, "Phrygian fall"),
    Progression("harmonic_turn", "minor", ("i", "iv", "bVI", "V"), 8, "Harmonic-minor turn: ends on the dominant"),
    Progression("andalusian", "minor", ("i", "bVII", "bVI", "V"), 8, "Andalusian descent"),
    Progression("minor_plagal", "minor", ("i", "iv", "i", "iv"), 7, "Minor plagal rock"),
    Progression("dark_climb", "minor", ("i", "bVI", "iv", "V"), 7, "Dark climb to the dominant"),
    Progression("minor_four", "minor", ("i", "bVII", "bVI", "bVII"), 5, "Open minor four"),
    Progression("pop_minor", "minor", ("i", "bVI", "bIII", "bVII"), 3, "The smooth minor pop loop"),
    Progression("soul_loop", "major", ("I", "vi", "ii", "V"), 3, "Soul turnaround"),
    Progression("mellow_plagal", "major", ("I", "IV", "I", "IV"), 2, "Mellow two-chord rock"),
    Progression("sunny_four", "major", ("I", "V", "vi", "IV"), 1, "Sunny four-chord loop"),
)  # fmt: skip

BY_ID = {p.id: p for p in PROGRESSIONS}


def ranked(mode: str) -> list[Progression]:
    """Progressions for the mode, darkest first."""
    return sorted((p for p in PROGRESSIONS if p.mode == mode), key=lambda p: -p.dark)


def mode_of(key: str) -> str:
    return key.split()[1]


def chord_names(key: str, progression_id: str) -> list[str]:
    root, mode = key.split()
    prog = BY_ID[progression_id]
    flats = root in (FLAT_MINOR_ROOTS if mode == "minor" else FLAT_MAJOR_ROOTS)
    out = []
    for numeral in prog.numerals:
        offset, quality = DEGREES[numeral]
        name = NOTES[(NOTES.index(root) + offset) % 12]
        use_flat = flats or numeral.startswith("b")  # a lowered degree is written with a flat
        out.append((FLAT_NAMES.get(name, name) if use_flat else name) + quality)
    return out


def prompt_phrase(key: str, progression_id: str) -> str:
    """Text for the caption, for example 'chord progression Fm - Gb - Fm - Gb, one chord a bar'."""
    return f"chord progression {' - '.join(chord_names(key, progression_id))}, one chord per bar"


def options() -> dict[str, list[dict[str, object]]]:
    """What the Brief screen lists, for each mode, darkest first."""
    return {
        mode: [
            {"id": p.id, "roman": p.roman, "dark": p.dark, "label": p.label}
            for p in ranked(mode)
        ]
        for mode in ("minor", "major")
    }
