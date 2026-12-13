"""Checking a tour against the screen it will be shown on.

A tour is only as good as its weakest step: one card pointing at nothing, or asking for a value
the control does not have, loses the person's trust in all the others. So every step the model
returns is checked here against the live snapshot of the screen. A step is fixed when the fix is
certain (a value spelled a little differently), turned into a plain explanation when it cannot
be done right now (a locked control), and dropped when it cannot be trusted.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .models import Action, Anchor, Shape, TourStep

MAX_TITLE_WORDS = 6
MAX_BODY_WORDS = 40
MAX_TEXT_VALUE = 300

# What can be done to each kind of control, most specific first.
ALLOWED: dict[str, tuple[Action, ...]] = {
    "button": ("click", "look"),
    "nav": ("click", "look"),
    "choice": ("choose", "look"),
    "multi": ("choose", "look"),
    "select": ("choose", "look"),
    "toggle": ("choose", "look"),
    "slider": ("set", "look"),
    "number": ("set", "look"),
    "text": ("set", "look"),
    "region": ("look",),
    "other": ("look",),
}
DEFAULT_SHAPE: dict[str, Shape] = {
    "button": "arrow",
    "nav": "arrow",
    "choice": "circle",
    "multi": "circle",
    "select": "circle",
    "toggle": "circle",
    "slider": "circle",
    "number": "circle",
    "text": "box",
    "region": "box",
    "other": "box",
}
_ON = {"on", "yes", "true", "enabled", "enable", "1"}
_OFF = {"off", "no", "false", "disabled", "disable", "0"}


@dataclass
class Issue:
    index: int
    target: str
    code: str  # "unknown_target", "bad_value", "duplicate"
    message: str

    @property
    def retryable(self) -> bool:
        return self.code in ("unknown_target", "bad_value")


@dataclass
class Checked:
    steps: list[TourStep] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    continues_on: str | None = None  # label of the screen a navigation step leads to


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def match_option(wanted: str, labels: Sequence[str]) -> str | None:
    """The option label a model's wording stands for, or None when it names none of them."""
    wanted = wanted.strip()
    if not wanted:
        return None
    for label in labels:
        if label.casefold() == wanted.casefold():
            return label
    key = _norm(wanted)
    keyed = {_norm(label): label for label in labels}
    if key in keyed:
        return keyed[key]
    if len(key) >= 3:
        inside = [lbl for k, lbl in keyed.items() if k and (key in k or k in key)]
        if inside:  # one option it plainly names; several means it is too vague to pick for them
            return inside[0] if len(inside) == 1 else None
    close = difflib.get_close_matches(key, list(keyed), n=1, cutoff=0.78)
    return keyed[close[0]] if close else None


def _number(text: str) -> float | None:
    m = re.search(r"-?\d+(?:[.,]\d+)?", text)
    return float(m.group(0).replace(",", ".")) if m else None


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")


def clip_words(text: str, limit: int) -> str:
    """At most ``limit`` words, cut at the end of a sentence when there is one in range."""
    words = " ".join(str(text).split())
    parts = words.split(" ")
    if len(parts) <= limit:
        return words
    cut = " ".join(parts[:limit])
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > len(cut) // 2 else cut.rstrip(",;:") + "…"


def _pick_action(asked: Any, anchor: Anchor, has_value: bool) -> Action:
    """The action asked for if the control allows it; else the nearest one that works."""
    allowed = ALLOWED.get(anchor.kind, ("look",))

    def works(action: str) -> bool:
        return action in allowed and (has_value or action not in ("choose", "set"))

    if asked == "look":
        return "look"
    if asked in ("click", "choose", "set") and works(asked):
        return asked
    for action in allowed:
        if action != "look" and works(action):
            return action
    return "look"


def _check_value(anchor: Anchor, action: Action, raw: str) -> tuple[str | None, bool, str | None]:
    """(canonical value, already set, problem). A problem means the step cannot be trusted."""
    if action == "click" or action == "look":
        return None, False, None
    if anchor.kind in ("choice", "multi", "select"):
        labels = [o.label for o in anchor.options]
        label = match_option(raw, labels)
        if label is None:
            return None, False, f"{raw!r} is not one of: {', '.join(labels)}"
        option = next(o for o in anchor.options if o.label == label)
        if option.disabled:
            return label, False, None  # handled by the caller as locked
        return label, option.selected, None
    if anchor.kind == "toggle":
        word = raw.strip().casefold()
        wanted = "on" if word in _ON else "off" if word in _OFF else None
        if wanted is None:
            return None, False, f"{raw!r} is not on or off"
        return wanted, (anchor.value or "").casefold() == wanted, None
    if anchor.kind in ("slider", "number"):
        num = _number(raw)
        if num is None:
            return None, False, f"{raw!r} is not a number"
        if anchor.min is not None:
            num = max(num, anchor.min)
        if anchor.max is not None:
            num = min(num, anchor.max)
        now = _number(anchor.value or "")
        return _fmt(num), now is not None and abs(now - num) < 1e-9, None
    if anchor.kind == "text":
        text = " ".join(raw.split())[:MAX_TEXT_VALUE]
        return text, text == (anchor.value or ""), None
    return None, False, None


def check_tour(raw_steps: Any, anchors: Sequence[Anchor], max_steps: int) -> Checked:
    """Turn what the model said into steps that are safe to show."""
    out = Checked()
    by_id: Mapping[str, Anchor] = {a.id: a for a in anchors}
    if not isinstance(raw_steps, list):
        return out
    seen: set[tuple[str, str | None, str]] = set()
    for i, raw in enumerate(raw_steps):
        if not isinstance(raw, dict):
            continue
        target = str(raw.get("target", "")).strip()
        anchor = by_id.get(target)
        if anchor is None:
            out.issues.append(Issue(i, target, "unknown_target", f"{target!r} is not a control"))
            continue
        title = clip_words(raw.get("title") or anchor.label, MAX_TITLE_WORDS)
        body = clip_words(raw.get("body") or anchor.purpose or "", MAX_BODY_WORDS)
        raw_value = "" if raw.get("value") is None else str(raw["value"])
        action = _pick_action(raw.get("action"), anchor, bool(raw_value.strip()))
        value, already, problem = _check_value(anchor, action, raw_value)
        if problem:
            out.issues.append(Issue(i, target, "bad_value", problem))
            continue
        locked = not anchor.enabled
        if action in ("choose", "set") and anchor.kind in ("choice", "multi", "select") and value:
            option = next((o for o in anchor.options if o.label == value), None)
            locked = locked or bool(option and option.disabled)
        if locked:
            reason = anchor.disabled_reason.strip()
            action, value, already = "look", None, False
            note = f"Locked right now: {reason}" if reason else "Locked right now."
            body = clip_words(f"{note} {body}", MAX_BODY_WORDS + 12)
        key = (target, value, action)
        if key in seen:
            out.issues.append(Issue(i, target, "duplicate", "same step twice"))
            continue
        seen.add(key)
        shape = raw.get("shape") if raw.get("shape") in ("circle", "box", "arrow") else None
        step = TourStep(
            target=target,
            action=action,
            value=value,
            shape=shape or DEFAULT_SHAPE.get(anchor.kind, "box"),
            title=title,
            body=body,
            already=already,
            locked=locked,
        )
        out.steps.append(step)
        if anchor.kind == "nav" and action == "click" and (anchor.value or "") != "current":
            out.continues_on = anchor.label  # what comes after is another screen's business
            break
    del out.steps[max_steps:]
    return out
