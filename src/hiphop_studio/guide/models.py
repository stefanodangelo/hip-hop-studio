"""What the browser sends (a snapshot of the screen) and what it gets back (an answer and a tour).

The snapshot is the single source of truth for what can be pointed at. The assistant never sees
the page itself and never knows the names of controls in advance: whatever the app marks as an
anchor shows up here, with its label, kind, options and current value.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AnchorKind = Literal[
    "button",  # does something when pressed
    "nav",  # switches to another screen
    "choice",  # one option out of a few, shown as buttons
    "multi",  # several options out of a list, shown as chips
    "select",  # a dropdown
    "toggle",  # on or off
    "slider",
    "number",
    "text",
    "region",  # a panel or area that can be explained but not changed
    "other",
]
Action = Literal["look", "click", "choose", "set"]
Shape = Literal["circle", "box", "arrow"]
Mode = Literal["tour", "answer", "search", "not_covered"]

MAX_ANCHORS = 300


class Option(BaseModel):
    label: str = Field(max_length=80)
    selected: bool = False
    disabled: bool = False


class Anchor(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field(max_length=120)
    kind: AnchorKind = "other"
    purpose: str = Field("", max_length=800)  # what the app itself says this control does
    section: str = Field("", max_length=120)  # the panel it sits in
    options: list[Option] = Field(default_factory=list, max_length=60)
    value: str | None = Field(None, max_length=120)  # current value, as text
    min: float | None = None
    max: float | None = None
    enabled: bool = True
    disabled_reason: str = Field("", max_length=300)


class UiSnapshot(BaseModel):
    screen: str = Field("", max_length=60)
    screen_label: str = Field("", max_length=80)
    facts: list[str] = Field(default_factory=list, max_length=12)  # short lines about app state
    anchors: list[Anchor] = Field(default_factory=list, max_length=MAX_ANCHORS)


class Continuation(BaseModel):
    """Set when a tour moved to another screen and the rest of it is asked for there."""

    goal: str = Field(max_length=500)
    done: list[str] = Field(default_factory=list, max_length=12)  # titles of steps already shown


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    ui: UiSnapshot = Field(default_factory=UiSnapshot)
    continuation: Continuation | None = None


class TourStep(BaseModel):
    target: str
    action: Action
    value: str | None = None
    shape: Shape = "box"
    title: str
    body: str
    already: bool = False  # the control already has this value
    locked: bool = False  # the control cannot be changed right now


class Source(BaseModel):
    chunk: str
    title: str
    heading: str = ""
    url: str | None = None


class AskResponse(BaseModel):
    mode: Mode
    answer: str
    tour: list[TourStep] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)  # things the person may want to know
    continues_on: str | None = None  # label of the screen the tour hands over to
    model: str | None = None
    ms: int = 0
