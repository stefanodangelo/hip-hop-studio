"""The words sent to the model: fixed rules, then the question, the screen and the wiki excerpts.

Nothing here is about a particular app. What the app is about comes in through the wiki excerpts
and the control list, so rewriting the wiki or adding screens needs no change in this file.
"""

from __future__ import annotations

from collections.abc import Sequence

from .models import Anchor, Continuation, UiSnapshot
from .wiki import Chunk, tokens

SYSTEM = """You are the help assistant inside a web app. You answer questions about the app using \
only the WIKI EXCERPTS and the CONTROLS below, and you can guide the person through the screen \
by pointing at controls one at a time.

Reply with JSON:
- plan: one short sentence on which controls and values fit the question.
- answer: one to three plain sentences that answer the question directly.
- tour: the controls to point at, in the order to use them. Three to seven steps. Leave it empty \
when the answer needs no clicking, or when no listed control applies.
- sources: the ids of the excerpts you used.

Rules for tour steps:
- target is the id of a listed control. Never make one up.
- action: "choose" picks an option, "set" types or slides to a value, "click" presses a button, \
"look" explains a control without changing it.
- value: for "choose", copy one option label exactly as listed. For "set", a number or short text.
- Pick few settings and pick them well. If a control already has a fitting value, use "look".
- A control marked locked can only be explained with "look".
- title: at most six words. body: at most 35 words. Say what the control does and why this \
choice fits the question. Use the wiki's words.
- Never say you changed or pressed anything. The person does it.
- Finish with the button that makes or applies the result, only if it is listed.
If the excerpts do not contain the answer, say so in "answer" and leave the tour empty."""

MAX_EXCERPT_CHARS = 1400
MAX_EXCERPTS_TOTAL = 7000
MAX_PURPOSE_CHARS = 170


def rank_anchors(
    question: str, chunks: Sequence[Chunk], anchors: Sequence[Anchor], limit: int
) -> list[Anchor]:
    """Keep the controls most likely to matter when there are too many for the prompt.
    Navigation is always kept; the on-screen order is kept."""
    if len(anchors) <= limit:
        return list(anchors)
    asked = set(tokens(question))
    heard = {w for c in chunks for w in tokens(c.text)}

    def score(a: Anchor) -> float:
        words = set(tokens(" ".join([a.label, a.purpose, *(o.label for o in a.options)])))
        return 3.0 * len(words & asked) + len(words & heard) + (100.0 if a.kind == "nav" else 0.0)

    keep = {a.id for a in sorted(anchors, key=score, reverse=True)[:limit]}
    return [a for a in anchors if a.id in keep]


def _first_sentences(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    cut = flat[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0] + "…"


def _control_line(a: Anchor) -> str:
    parts = [a.id, a.kind, a.label]
    if a.kind in ("choice", "multi", "select") and a.options:
        listed = " / ".join(o.label + ("*" if o.selected else "") for o in a.options)
        parts.append(f"options (* = on now): {listed}")
    elif a.kind in ("slider", "number"):
        bounds = f" ({a.min:g} to {a.max:g})" if a.min is not None and a.max is not None else ""
        parts.append(f"now: {a.value or '?'}{bounds}")
    elif a.kind == "toggle":
        parts.append(f"now: {a.value or '?'}")
    if a.kind == "nav" and a.value == "current":
        parts.append("YOU ARE HERE (this screen is already open)")
    if not a.enabled:
        parts.append(f"LOCKED{': ' + a.disabled_reason if a.disabled_reason else ''}")
    if a.purpose:
        parts.append(_first_sentences(a.purpose, MAX_PURPOSE_CHARS))
    return " | ".join(parts)


def _controls_block(anchors: Sequence[Anchor]) -> str:
    lines: list[str] = []
    section: str | None = None
    for a in anchors:
        if a.section != section:
            section = a.section
            if section:
                lines.append(f"[{section}]")
        lines.append(_control_line(a))
    return "\n".join(lines)


def _excerpts_block(chunks: Sequence[Chunk]) -> str:
    blocks: list[str] = []
    used = 0
    for c in chunks:
        text = (
            _first_sentences(c.text, MAX_EXCERPT_CHARS)
            if len(c.text) > MAX_EXCERPT_CHARS
            else c.text
        )
        where = c.page_title + (
            f" > {c.heading}" if c.heading and c.heading != c.page_title else ""
        )
        block = f"[{c.id}] {where}\n{text}"
        if used + len(block) > MAX_EXCERPTS_TOTAL and blocks:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


def build_user_prompt(
    question: str,
    ui: UiSnapshot,
    chunks: Sequence[Chunk],
    anchors: Sequence[Anchor],
    continuation: Continuation | None = None,
    problems: Sequence[str] = (),
) -> str:
    out = []
    if continuation:
        done = "; ".join(continuation.done) or "none"
        out.append(
            f"QUESTION\n{continuation.goal}\n\nThe person is partway through a tour for this "
            f"question and has moved to a new screen. Steps already shown: {done}. Give only "
            "the steps still needed, using the controls on this screen."
        )
    else:
        out.append(f"QUESTION\n{question}")
    screen = ui.screen_label or ui.screen or "unknown"
    state = "\n".join(f"- {f}" for f in ui.facts) if ui.facts else "- (nothing special)"
    out.append(f"SCREEN: {screen}\nSTATE\n{state}")
    out.append(f"WIKI EXCERPTS\n{_excerpts_block(chunks)}")
    out.append(
        "CONTROLS (id | kind | label | details | what it does)\n"
        f"{_controls_block(anchors) or '(none on this screen)'}"
    )
    if problems:
        listed = "\n".join(f"- {p}" for p in problems)
        out.append(f"Your previous answer had problems. Fix them and answer again:\n{listed}")
    return "\n\n".join(out)
