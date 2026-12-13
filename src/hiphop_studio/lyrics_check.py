"""Does a lyric fit its section? A rough count, not a verdict.

The vocal model sings what it is given in the bars it is given. Too many syllables for the
bars and it rushes or drops words; too few and it leaves air. This counts syllables per bar
and per second from the text alone, so Claude (or you) can fix a verse before spending a
generation on it. English only, and the count is a heuristic, so the numbers are estimates."""

from __future__ import annotations

import re
from typing import Any

# Syllables per bar that a rapper can usually land at a normal tempo, and where it gets hard.
COMFORT = (6, 14)
DENSE = 18
SPARSE = 3
FAST_PER_SECOND = 6.5  # past this the words blur at almost any tempo

_VOWEL_GROUPS = re.compile(r"[aeiouy]+")
_TAG = re.compile(r"^\s*\[[^\]]*\]\s*$")
_WORD = re.compile(r"[a-z']+")
_SPECIAL = {
    "the": 1, "a": 1, "i": 1, "you": 1, "your": 1, "our": 1, "fire": 2, "hour": 2, "every": 2,
    "different": 2, "business": 2, "heaven": 2, "evening": 2, "camera": 3, "family": 3,
    "favorite": 3, "interesting": 3, "beautiful": 3, "poem": 2, "real": 1, "really": 2,
    "people": 2, "area": 3, "idea": 3, "lion": 2, "being": 2, "doing": 2, "going": 2,
}  # fmt: skip


def syllables(word: str) -> int:
    """Syllables in one English word (an estimate, never less than one)."""
    w = word.lower().strip("'")
    if not w:
        return 0
    if w in _SPECIAL:
        return _SPECIAL[w]
    w = re.sub(r"'(s|d|ll|re|ve|t)$", "", w)
    groups = len(_VOWEL_GROUPS.findall(w))
    if w.endswith("e") and not w.endswith(("le", "ee", "ie")) and groups > 1:
        groups -= 1
    if re.search(r"(ed)$", w) and not re.search(r"[td]ed$", w) and groups > 1:
        groups -= 1
    if re.search(r"[^aeiou]es$", w) and not re.search(r"(ch|sh|ss|x|z|ge|ce)es$", w) and groups > 1:
        groups -= 1
    return max(groups, 1)


def line_syllables(line: str) -> int:
    return sum(syllables(w) for w in _WORD.findall(line.lower().replace("’", "'")))


def lines_of(text: str) -> list[str]:
    """The singable lines: blank lines and [tags] are not lyrics."""
    return [x.strip() for x in text.splitlines() if x.strip() and not _TAG.match(x)]


def check_section(label: str, text: str, bars: int, bpm: float) -> dict[str, Any]:
    lines = lines_of(text)
    counts = [line_syllables(x) for x in lines]
    total = sum(counts)
    seconds = bars * 4 * 60.0 / bpm
    per_bar = total / bars if bars else 0.0
    per_second = total / seconds if seconds else 0.0
    findings: list[str] = []
    if not lines:
        findings.append("no lyrics")
    else:
        if per_bar > DENSE or per_second > FAST_PER_SECOND:
            findings.append(
                f"too dense: about {per_bar:.0f} syllables a bar ({per_second:.1f} a second); "
                "cut words or give it more bars"
            )
        elif per_bar < SPARSE and bars >= 2:
            findings.append(
                f"very sparse: about {per_bar:.1f} syllables a bar; fine for a chant, "
                "otherwise add lines or shorten the section"
            )
        elif per_bar > COMFORT[1]:
            findings.append(f"busy: about {per_bar:.0f} syllables a bar; fast but doable")
        heavy = [i + 1 for i, c in enumerate(counts) if c > DENSE]
        if heavy and per_bar <= DENSE:
            findings.append(f"line(s) {', '.join(map(str, heavy))} are over {DENSE} syllables")
        if len(lines) > bars:
            findings.append(f"{len(lines)} lines for {bars} bars: some lines get under a bar each")
        elif bars % len(lines) and len(lines) not in (bars, bars // 2) and bars >= 4:
            findings.append(
                f"{len(lines)} lines over {bars} bars do not divide evenly; "
                "lines land best one per bar or one per two bars"
            )
    return {
        "section": label,
        "bars": bars,
        "lines": len(lines),
        "syllables": total,
        "per_bar": round(per_bar, 1),
        "per_second": round(per_second, 1),
        "line_syllables": counts,
        "findings": findings,
        "ok": not any(not f.startswith("busy") for f in findings),
    }


def check_song(
    sections: list[dict[str, Any]], lyrics: dict[str, str], bpm: float
) -> dict[str, Any]:
    """`sections` are labelled ({label, bars}); `lyrics` maps a label to its text. Sections with
    no lead text are left out, as the song leaves them instrumental there."""
    by_label = {s["label"]: s for s in sections}
    unknown = [k for k in lyrics if k not in by_label]
    results = [
        check_section(s["label"], lyrics[s["label"]], s["bars"], bpm)
        for s in sections
        if lyrics.get(s["label"], "").strip()
    ]
    problems = [r["section"] for r in results if not r["ok"]]
    out: dict[str, Any] = {
        "bpm": bpm,
        "sections": results,
        "needs_work": problems,
        "note": "Estimated from the text alone: syllable counts are approximate and say nothing "
        "about how the words sound. Listen before trusting it.",
    }
    if unknown:
        out["unknown_sections"] = unknown
    return out
