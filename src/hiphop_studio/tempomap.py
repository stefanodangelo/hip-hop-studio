"""Tempo over the bars of a song take (R6).

Until R6 every song had one tempo, so a bar was always 240 / bpm seconds long and a bar line was
`(bar - 1) * total / bars` samples in. A beat switch can change the tempo from some bar on, so
bar positions now come from a map: a list of (first bar, bpm). A take without a switch has a
one-entry map and gives the same positions as before."""

from __future__ import annotations

from dataclasses import dataclass

BEATS_PER_BAR = 4


@dataclass(frozen=True)
class TempoMap:
    changes: tuple[tuple[int, float], ...]  # (first bar, bpm), the first entry starts at bar 1
    bars: int

    def __post_init__(self) -> None:
        if not self.changes or self.changes[0][0] != 1:
            raise ValueError("a tempo map starts at bar 1")
        firsts = [b for b, _ in self.changes]
        if firsts != sorted(set(firsts)) or any(b > self.bars for b in firsts):
            raise ValueError("tempo changes must be in order, one per bar, inside the song")
        if any(bpm <= 0 for _, bpm in self.changes):
            raise ValueError("tempo must be positive")

    @classmethod
    def uniform(cls, bpm: float, bars: int) -> TempoMap:
        return cls(((1, float(bpm)),), bars)

    @classmethod
    def from_list(cls, changes: list[list[float]] | None, bpm: float, bars: int) -> TempoMap:
        if not changes:
            return cls.uniform(bpm, bars)
        return cls(tuple((int(b), float(t)) for b, t in changes), bars)

    def to_list(self) -> list[list[float]]:
        return [[b, t] for b, t in self.changes]

    @property
    def uniform_bpm(self) -> float | None:
        return self.changes[0][1] if len(self.changes) == 1 else None

    def bpm_at(self, bar: int) -> float:
        bpm = self.changes[0][1]
        for first, t in self.changes:
            if first <= bar:
                bpm = t
        return bpm

    def bar_seconds(self, bar: int) -> float:
        return 240.0 / self.bpm_at(bar)

    def start_s(self, bar: int) -> float:
        """Seconds from the start of the song to the start of the 1-based bar (bars + 1 = end)."""
        bar = max(1, min(bar, self.bars + 1))
        total, cursor = 0.0, 1
        for first, _t in self.changes[1:] + ((self.bars + 1, 0.0),):
            stop = min(first, bar)
            total += (stop - cursor) * 240.0 / self.bpm_at(cursor)
            cursor = stop
            if cursor >= bar:
                break
        return total

    @property
    def total_s(self) -> float:
        return self.start_s(self.bars + 1)

    def beat_s(self, absolute_beat: float) -> float:
        """Seconds at an absolute, zero-based beat (fractions allowed)."""
        bar0, beat = divmod(absolute_beat, BEATS_PER_BAR)
        bar = int(bar0) + 1
        if bar > self.bars:
            return self.total_s
        return self.start_s(bar) + beat / BEATS_PER_BAR * self.bar_seconds(bar)

    def sample(self, seconds: float, total_samples: int) -> int:
        return int(round(seconds / self.total_s * total_samples))

    def bar_sample(self, bar: int, total_samples: int) -> int:
        return self.sample(self.start_s(bar), total_samples)

    def segment(self, bar: int) -> tuple[int, int]:
        """First and last bar of the stretch of constant tempo that holds `bar`."""
        first, last = 1, self.bars
        for start, _ in self.changes:
            if start <= bar:
                first = start
            elif start > bar:
                last = start - 1
                break
        return first, last

    def switches_in(self, start: int, end: int) -> list[int]:
        """Bars in (start, end] where the tempo changes: a region with any is not one tempo."""
        return [b for b, _ in self.changes[1:] if start < b <= end]

    def with_switch(self, bar: int, bpm: float) -> TempoMap:
        """The same map with the tempo from `bar` on set to `bpm`, which drops later changes."""
        kept = tuple((b, t) for b, t in self.changes if b < bar)
        new = kept + ((bar, float(bpm)),)
        # a switch to the same tempo adds nothing
        merged = [new[0]]
        for b, t in new[1:]:
            if t != merged[-1][1]:
                merged.append((b, t))
        return TempoMap(tuple(merged), self.bars)
