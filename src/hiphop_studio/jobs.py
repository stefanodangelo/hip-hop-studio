"""Job vocabulary shared by every engine: what can be asked for and what comes back."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class JobType(str, Enum):
    GENERATE = "generate"  # text (and lyrics) to music
    COVER = "cover"  # same notes, new sound
    REPAINT = "repaint"  # regenerate a time region
    LEGO = "lego"  # add one track over existing audio
    EXTRACT = "extract"  # pull one track out of a mix
    COMPLETE = "complete"  # build an accompaniment around a partial recording
    SEPARATE = "separate"  # stem split with a dedicated separation model (RoFormer)


NEEDS_SOURCE = frozenset(t for t in JobType if t is not JobType.GENERATE)
# ACE-Step's model table marks only the base models for these three tasks.
BASE_ONLY = frozenset({JobType.LEGO, JobType.EXTRACT, JobType.COMPLETE})

MIN_DURATION_S = 10.0
MAX_DURATION_S = 600.0


def bar_seconds(bpm: float, beats_per_bar: int = 4) -> float:
    """Length of one bar in seconds, counting beats at the stated BPM."""
    return beats_per_bar * 60.0 / bpm


@dataclass
class JobSpec:
    type: JobType
    prompt: str = ""
    lyrics: str = ""
    duration_s: float = 30.0
    bpm: int | None = None
    key: str | None = None
    seed: int = 0
    source_audio: Path | None = None
    start_s: float = 0.0
    end_s: float = -1.0  # -1 means "to the end"
    track: str | None = None  # lego / extract
    tracks: tuple[str, ...] = ()  # complete
    model: str = "turbo"  # "turbo" or "base"
    strength: float = 1.0  # cover strength
    label: str = ""  # shown in reports, e.g. "lego/backing_vocals"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def display(self) -> str:
        return self.label or self.type.value

    def validate(self) -> None:
        if self.model not in {"turbo", "base"}:
            raise ValueError(f"model must be 'turbo' or 'base', got {self.model!r}")
        if self.type in BASE_ONLY and self.model != "base":
            raise ValueError(f"{self.type.value} needs the base model (model='base')")
        if self.type in NEEDS_SOURCE:
            if self.source_audio is None:
                raise ValueError(f"{self.type.value} needs source_audio")
            if not Path(self.source_audio).is_file():
                raise ValueError(f"source_audio not found: {self.source_audio}")
        if self.type is JobType.GENERATE and not (
            MIN_DURATION_S <= self.duration_s <= MAX_DURATION_S
        ):
            raise ValueError(f"duration must be {MIN_DURATION_S:g} to {MAX_DURATION_S:g} seconds")
        if self.type in {JobType.REPAINT, JobType.LEGO}:
            if self.start_s < 0 or (self.end_s != -1 and self.end_s <= self.start_s):
                raise ValueError("region needs 0 <= start_s < end_s (or end_s = -1 for the end)")
        if self.type in {JobType.LEGO, JobType.EXTRACT} and not self.track:
            raise ValueError(f"{self.type.value} needs a track name")
        if self.type is JobType.COMPLETE and not self.tracks:
            raise ValueError("complete needs at least one track to add")
        if not 0.0 <= self.strength <= 1.0:
            raise ValueError("strength must be between 0 and 1")


@dataclass
class JobResult:
    type: JobType
    backend: str
    label: str
    status: str  # "ok", "failed" or "skipped"
    seconds: float | None = None
    baseline_vram_mib: int | None = None
    peak_vram_mib: int | None = None
    outputs: list[str] = field(default_factory=list)
    error: str | None = None
    notes: list[str] = field(default_factory=list)
    submitted: dict[str, Any] = field(default_factory=dict)
    audio: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type.value,
            "backend": self.backend,
            "label": self.label,
            "status": self.status,
            "seconds": self.seconds,
            "baseline_vram_mib": self.baseline_vram_mib,
            "peak_vram_mib": self.peak_vram_mib,
            "outputs": self.outputs,
            "error": self.error,
            "notes": self.notes,
            "submitted": self.submitted,
            "audio": self.audio,
        }
