"""The Brief: every song-level input from the plan's Brief screen.

The schema is final for R1 to R6 so that songs made now open in later releases. Inputs for later
releases (vocals R4, sample R5, MiniMax R6) are stored but switched off by `features.py`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Subgenre = Literal[
    "boom_bap",
    "trap",
    "drill_uk",
    "drill_ny",
    "plugg",
    "rage",
    "phonk",
    "lofi",
    "west_coast",
    "melodic_trap",
]
Feel = Literal["normal", "half_time", "double_time"]
KeyColour = Literal["dark_minor", "phrygian_dark", "soulful_major"]
Backbeat = Literal["clap", "snare"]
Hats = Literal["eighths", "sixteenths", "triplet_rolls", "drill_slides"]
Bass808 = Literal["long", "sliding", "distorted", "none"]
VocalLayer = Literal["lead", "adlibs", "vocalisms"]
Engine = Literal["acestep", "minimax"]
KeyRoot = Literal["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

MAX_INSTRUMENTS = 3


class SampleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["none", "upload", "generate"] = "none"
    file: str | None = None
    description: str = ""
    practice_only: bool = False
    # R5: what the Sample screen sets. In sample mode the Brief's tempo and key follow from these.
    loop_start_s: float = Field(0.0, ge=0.0, le=600.0)
    loop_bars: Literal[1, 2, 4, 8] = 2  # bars of the sample as recorded
    time: Literal["normal", "half", "double"] = "normal"
    bpm_source: float | None = Field(None, ge=30.0, le=300.0)  # your correction of the detection
    bpm: int | None = Field(None, ge=60, le=200)  # a song tempo a few percent off the sample's
    key: str | None = Field(None, max_length=20)  # your correction, for example "A minor"
    pitch: int = Field(0, ge=-12, le=12)  # semitones
    flip: Literal["loop", "chop", "reverse"] = "loop"
    clean: Literal["none", "no_drums"] = "none"
    detected_bpm: float | None = None
    bpm_confidence: float = 0.0
    detected_key: str | None = None
    key_confidence: float = 0.0
    duration_s: float = 0.0
    loops: dict[str, float] = Field(default_factory=dict)  # suggested loop start per bar count


class VocalSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layers: list[VocalLayer] = Field(default_factory=list)
    voice: str = ""

    @field_validator("layers")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("vocal layers must be unique")
        return v


class HarmonySpec(BaseModel):
    """The optional harmony lock: one progression, named in the prompt for the whole song."""

    model_config = ConfigDict(extra="forbid")

    lock: bool = False
    progression: str | None = None  # an id from harmony.PROGRESSIONS


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subgenre: Subgenre = "trap"
    bpm: int = Field(140, ge=60, le=200)
    feel: Feel = "half_time"
    swing: int = Field(0, ge=0, le=65)
    key_colour: KeyColour = "dark_minor"
    key_root: KeyRoot | None = None  # None: the subgenre's usual root
    backbeat: Backbeat = "clap"
    hats: list[Hats] = Field(default_factory=lambda: ["sixteenths", "triplet_rolls"])
    bass808: list[Bass808] = Field(default_factory=lambda: ["long", "sliding"])
    instruments: list[str] = Field(default_factory=list)  # ids from phrases.INSTRUMENTS
    lead: str | None = None  # the starred instrument; defaults to the first
    sample: SampleSpec = Field(default_factory=SampleSpec)
    loop_bars: Literal[2, 4, 8] = 4
    vocals: VocalSpec = Field(default_factory=VocalSpec)
    harmony: HarmonySpec = Field(default_factory=HarmonySpec)
    seed: int = Field(7, ge=0, le=2**31 - 1)
    takes: int = Field(3, ge=1, le=4)
    engine: Engine = "acestep"
    notes: str = Field("", max_length=300)  # free text, passes the banned-word filter

    @field_validator("hats")
    @classmethod
    def _hats(cls, v: list[str]) -> list[str]:
        if not 1 <= len(v) <= 2 or len(set(v)) != len(v):
            raise ValueError("pick one or two different hi-hat styles")
        return v

    @field_validator("bass808")
    @classmethod
    def _bass(cls, v: list[str]) -> list[str]:
        if not v or len(set(v)) != len(v):
            raise ValueError("pick at least one 808 option, each once")
        if "none" in v and len(v) > 1:
            raise ValueError("'none' cannot be combined with other 808 options")
        return v

    @model_validator(mode="after")
    def _harmony(self) -> Brief:
        from .harmony import BY_ID  # local import: harmony imports keycheck only

        h = self.harmony
        if h.progression is not None and h.progression not in BY_ID:
            raise ValueError(f"unknown progression {h.progression!r}")
        if h.lock:
            if h.progression is None:
                raise ValueError("pick a chord progression to lock the harmony")
            want = "minor" if self.is_minor else "major"
            if BY_ID[h.progression].mode != want:
                raise ValueError(
                    f"that progression is {BY_ID[h.progression].mode}: pick a {want} one"
                )
        return self

    @model_validator(mode="after")
    def _instruments(self) -> Brief:
        from .phrases import INSTRUMENTS  # local import: phrases imports Subgenre from here

        if len(self.instruments) > MAX_INSTRUMENTS:
            raise ValueError(f"pick at most {MAX_INSTRUMENTS} instruments")
        if len(set(self.instruments)) != len(self.instruments):
            raise ValueError("each instrument can be picked once")
        unknown = [i for i in self.instruments if i not in INSTRUMENTS]
        if unknown:
            raise ValueError(f"unknown instruments: {', '.join(unknown)}")
        if self.instruments:
            if self.lead is None:
                self.lead = self.instruments[0]
            elif self.lead not in self.instruments:
                raise ValueError("the lead must be one of the picked instruments")
        else:
            self.lead = None
        return self

    @property
    def is_minor(self) -> bool:
        return self.key_colour != "soulful_major"
