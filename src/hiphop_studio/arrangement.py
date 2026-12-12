"""The Arrangement: sections (what the model is told) and events (what code does, exactly).

Sections set the exact song length in bars and the section tags the model generates against.
Events are applied by code to the stems, so they land on the bar they are drawn on."""

from __future__ import annotations

import secrets
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SectionKind = Literal["intro", "verse", "hook", "bridge", "outro"]
EventType = Literal[
    "beat_stop",
    "drop_out",
    "only_808",
    "filter",
    "riser",
    "hat_roll",
    "beat_switch",
    "producer_tag",
]
Lane = Literal["drums", "music"]
LANES: tuple[str, ...] = ("drums", "music")  # the beat lanes: what events and beat edits touch
VOCAL_LANES: tuple[str, ...] = ("lead", "adlibs", "vocalisms")  # R4
SAMPLE_LANE = "sample"  # R5: the arranged sample, exactly on the grid
INSTRUMENT_PREFIX = "inst_"  # R5: one lane per instrument added with "Add instrument here"
ALL_LANES: tuple[str, ...] = LANES + (SAMPLE_LANE,) + VOCAL_LANES
LANE_LABELS = {
    "drums": "Drums + 808",
    "music": "Music",
    "sample": "Sample",
    "lead": "Lead vocal",
    "adlibs": "Ad-libs",
    "vocalisms": "Vocalisms",
}


def is_instrument_lane(name: str) -> bool:
    rest = name[len(INSTRUMENT_PREFIX) :]
    return name.startswith(INSTRUMENT_PREFIX) and rest.replace("_", "").isalnum() and rest.islower()


def is_lane(name: str) -> bool:
    return name in ALL_LANES or is_instrument_lane(name)


def is_music_like(name: str) -> bool:
    """Lanes that events aimed at Music also reach: the sample and the added instruments."""
    return name == "music" or name == SAMPLE_LANE or is_instrument_lane(name)


def order_lanes(names) -> list[str]:  # noqa: ANN001
    names = list(names)
    return [n for n in ALL_LANES if n in names] + sorted(n for n in names if n not in ALL_LANES)


def lane_label(name: str) -> str:
    if name in LANE_LABELS:
        return LANE_LABELS[name]
    from .phrases import INSTRUMENTS  # noqa: PLC0415 - phrases does not import this module

    inst = INSTRUMENTS.get(name[len(INSTRUMENT_PREFIX) :])
    return inst.label if inst else name


MAX_TOTAL_BARS = 256  # a 4-minute song at 160 BPM is 160 bars
BEATS_PER_BAR = 4

# What each event does, which lanes it touches, and the release that ships it.
EVENT_INFO: dict[str, dict] = {
    "beat_stop": {
        "label": "Beat stop",
        "lanes": ["drums", "music"],
        "release": "R2",
        "help": "Mutes the beat for 2, 4 or 8 beats.",
    },
    "drop_out": {
        "label": "Drop-out",
        "lanes": ["drums"],
        "release": "R2",
        "help": "Removes the drums for one bar, usually right before a section.",
    },
    "only_808": {
        "label": "808 only",
        "lanes": ["drums", "music"],
        "release": "R2",
        "help": "Keeps kick and 808, mutes everything else.",
    },
    "filter": {
        "label": "Filter",
        "lanes": ["music"],
        "release": "R2",
        "help": "Low-pass sweep on the music, opening or closing over N bars.",
    },
    "riser": {
        "label": "Riser",
        "lanes": ["music"],
        "release": "R2",
        "help": "A riser or reverse cymbal that ends exactly on the bar.",
    },
    "producer_tag": {
        "label": "Producer tag",
        "lanes": ["music"],
        "release": "R2",
        "help": "Drops a tag audio file on a bar.",
    },
    "hat_roll": {
        "label": "Hat roll",
        "lanes": ["drums"],
        "release": "R3",
        "where": "studio",
        "help": "An AI edit, so it lives in the Studio: select the bars and use Add hi-hat rolls.",
    },
    "beat_switch": {
        "label": "Beat switch",
        "lanes": ["drums", "music"],
        "release": "R6",
        "where": "studio",
        "help": "A new generation, so it lives in the Studio: open Beat switch, pick the bar and "
        "the new subgenre, key or tempo.",
    },
}
SUPPORTED_EVENTS = {k for k, v in EVENT_INFO.items() if v["release"] == "R2"}

STOP_LENGTHS = (2, 4, 8)  # in beats: half a bar, one bar, two bars


def new_id() -> str:
    return secrets.token_hex(4)


LeadDelivery = Literal["flow", "energy", "double"]
AdlibDensity = Literal["sparse", "busy"]
AdlibDelivery = Literal["echo", "call_response", "hype"]
VocalismKind = Literal["ooh", "hum", "chant", "chop"]
VocalismDelivery = Literal["dry", "airy", "pitch_up", "pitch_down"]


class LeadPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool = False
    lyrics: str = Field("", max_length=2000)
    delivery: LeadDelivery = "flow"
    same_as: str | None = None  # id of an earlier section whose lead is copied here


class AdlibPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool = False
    cue: str = Field("", max_length=200)  # words to use, for example "yeah, uh, skrrt"
    density: AdlibDensity = "sparse"
    delivery: AdlibDelivery = "hype"
    same_as: str | None = None


class VocalismPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool = False
    kind: VocalismKind = "ooh"
    delivery: VocalismDelivery = "dry"
    same_as: str | None = None


class SectionVocals(BaseModel):
    """What each vocal layer does in one section. Layers are only used if the Brief has them."""

    model_config = ConfigDict(extra="forbid")

    lead: LeadPlan = Field(default_factory=LeadPlan)
    adlibs: AdlibPlan = Field(default_factory=AdlibPlan)
    vocalisms: VocalismPlan = Field(default_factory=VocalismPlan)


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=new_id)
    kind: SectionKind
    bars: int = Field(ge=1, le=64)
    name: str = Field("", max_length=40)
    vocals: SectionVocals = Field(default_factory=SectionVocals)


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=new_id)
    type: EventType
    bar: int = Field(ge=1, le=MAX_TOTAL_BARS)  # 1-based bar the event starts on (riser: ends on)
    beat: int = Field(1, ge=1, le=BEATS_PER_BAR)
    length_beats: int | None = None  # beat_stop
    length_bars: int | None = Field(None, ge=1, le=16)  # only_808, filter, riser
    direction: Literal["in", "out"] | None = None  # filter
    cutoff_hz: int = Field(400, ge=100, le=4000)  # the closed end of a filter sweep
    keep_808: bool = False  # drop_out: keep kick and 808, remove the rest of the drums
    riser_kind: Literal["riser", "reverse_cymbal"] = "riser"
    stems: list[Lane] = Field(default_factory=lambda: list(LANES))  # beat_stop
    asset: str | None = None  # producer_tag: file name in the project's assets folder
    gain_db: float = Field(-6.0, ge=-30.0, le=6.0)

    @field_validator("stems")
    @classmethod
    def _stems(cls, v: list[str]) -> list[str]:
        if not v or len(set(v)) != len(v):
            raise ValueError("stems must list each lane once, at least one")
        return v

    @model_validator(mode="after")
    def _per_type(self) -> Event:
        t = self.type
        if t == "beat_stop":
            self.length_beats = self.length_beats or 4
            if self.length_beats not in STOP_LENGTHS:
                raise ValueError("a beat stop lasts 2, 4 or 8 beats")
        elif t in ("only_808", "filter", "riser"):
            self.length_bars = self.length_bars or (4 if t == "filter" else 1)
            if t == "filter":
                self.direction = self.direction or "in"
        elif t == "drop_out":
            self.beat = 1  # a drop-out is a whole bar
        elif t == "producer_tag" and not self.asset:
            raise ValueError("a producer tag needs an uploaded audio file")
        if t in ("only_808", "filter", "riser", "drop_out"):
            self.beat = 1
        return self

    @property
    def start_beat(self) -> int:
        """Zero-based absolute beat the event starts on."""
        return (self.bar - 1) * BEATS_PER_BAR + (self.beat - 1)

    def span_beats(self) -> tuple[int, int]:
        """(start, end) in absolute beats, end exclusive. A riser ends where its bar starts."""
        s = self.start_beat
        if self.type == "beat_stop":
            return s, s + (self.length_beats or 4)
        if self.type == "drop_out":
            return s, s + BEATS_PER_BAR
        if self.type in ("only_808", "filter"):
            return s, s + (self.length_bars or 1) * BEATS_PER_BAR
        if self.type == "riser":
            return s - (self.length_bars or 1) * BEATS_PER_BAR, s
        return s, s + 1  # producer tag and the rest: the audio length is not known here


class Arrangement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sections: list[Section] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    levels: dict[str, float] = Field(default_factory=dict)  # lane level in dB, applied at render

    @field_validator("levels")
    @classmethod
    def _levels(cls, v: dict[str, float]) -> dict[str, float]:
        for lane, db in v.items():
            if not is_lane(lane):
                raise ValueError(f"unknown lane {lane!r}")
            if not -24.0 <= db <= 12.0:
                raise ValueError("lane levels are -24 to +12 dB")
        return v

    @property
    def total_bars(self) -> int:
        return sum(s.bars for s in self.sections)

    def section_ranges(self) -> list[tuple[Section, int, int]]:
        """Each section with its first and last bar (1-based, inclusive)."""
        out, bar = [], 1
        for s in self.sections:
            out.append((s, bar, bar + s.bars - 1))
            bar += s.bars
        return out

    def problems(self) -> list[str]:
        out: list[str] = []
        total = self.total_bars
        if total and not 4 <= total <= MAX_TOTAL_BARS:
            out.append(f"the song must be 4 to {MAX_TOTAL_BARS} bars (it is {total})")
        ids = [e.id for e in self.events]
        if len(set(ids)) != len(ids):
            out.append("event ids must be unique")
        for e in self.events:
            start, end = e.span_beats()
            name = EVENT_INFO[e.type]["label"]
            if total == 0:
                out.append("add at least one section before placing events")
                break
            if start < 0:
                out.append(f"{name} at bar {e.bar}: not enough bars before it")
            elif end > total * BEATS_PER_BAR:
                out.append(f"{name} at bar {e.bar}: runs past the end of the song")
        return out


def _sections(*plan: tuple[str, int]) -> list[Section]:
    return [Section(kind=k, bars=b) for k, b in plan]  # type: ignore[arg-type]


TEMPLATES: dict[str, dict] = {
    "standard_64": {
        "label": "Standard, 64 bars",
        "sections": [("intro", 4), ("hook", 8), ("verse", 16), ("hook", 8), ("verse", 16),
                     ("hook", 8), ("outro", 4)],
    },
    "short_32": {
        "label": "Short, 32 bars",
        "sections": [("intro", 4), ("verse", 8), ("hook", 8), ("verse", 8), ("outro", 4)],
    },
    "loop_16": {"label": "One loop, 16 bars", "sections": [("verse", 16)]},
}  # fmt: skip


def template(name: str) -> Arrangement:
    return Arrangement(sections=_sections(*TEMPLATES[name]["sections"]))


def default_arrangement() -> Arrangement:
    return template("standard_64")
