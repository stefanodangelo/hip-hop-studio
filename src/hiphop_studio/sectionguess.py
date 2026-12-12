"""A first guess at where an imported song's sections are.

It works on bars, not seconds, because the importer has already put the song on a bar grid: each bar
is described by its harmony, loudness and busyness, a boundary goes where the four bars after differ
most from the four before, and blocks that sound alike get the same kind. It is a guess, and the
section lines in Edit are how you correct it."""

from __future__ import annotations

from typing import Any

import numpy as np

from .arrangement import new_id
from .keycheck import chromagram
from .samples import onset_envelope

GRID = 4  # boundaries fall on multiples of this many bars
MAX_SECTION = 32
MIN_NOVELTY = 0.15
ALIKE = 0.25  # blocks closer than this are the same part
SHOULDER = 0.75
QUIETER = 0.85  # an intro is at most this loud compared with what follows


def bar_features(audio: np.ndarray, sr: int, bars: int) -> tuple[np.ndarray, np.ndarray]:
    """One row per bar: 12 pitch classes, loudness and onset density. Also the bar loudness."""
    mono = audio.mean(axis=1)
    env, fps = onset_envelope(mono, sr)
    env = np.maximum(env - env.min(), 0)
    edges = np.round(np.arange(bars + 1) * len(mono) / bars).astype(int)
    chroma = np.zeros((bars, 12))
    loud = np.zeros(bars)
    busy = np.zeros(bars)
    for i in range(bars):
        seg = mono[edges[i] : edges[i + 1]]
        c = chromagram(seg, sr, max_seconds=len(seg) / sr)
        chroma[i] = c / (np.linalg.norm(c) + 1e-12)
        loud[i] = float(np.sqrt(np.mean(seg**2))) if len(seg) else 0.0
        a, b = int(edges[i] / sr * fps), int(edges[i + 1] / sr * fps)
        busy[i] = float(env[a:b].mean()) if b > a and a < len(env) else 0.0
    feats = np.column_stack(
        [chroma, 1.5 * loud / (loud.max() + 1e-12), busy / (busy.max() + 1e-12)]
    )
    return feats, loud


def _boundaries(feats: np.ndarray, lead: int) -> list[int]:
    """Bar indexes (0-based) where a new section starts, the first bar not included."""
    bars = len(feats)
    grid = list(range(lead + GRID, bars - GRID + 1, GRID))
    if not grid:
        return []
    novelty = {
        b: float(
            np.linalg.norm(
                feats[max(lead, b - GRID) : b].mean(axis=0) - feats[b : b + GRID].mean(axis=0)
            )
        )
        for b in grid
    }
    values = np.array(list(novelty.values()))
    threshold = max(MIN_NOVELTY, float(values.mean() + 0.5 * values.std()))
    # next to a real change sits a shoulder about half its height; two changes four bars apart are
    # both near full height, so only the shoulders are dropped
    chosen = [
        b
        for b in grid
        if novelty[b] >= threshold
        and novelty[b] >= SHOULDER * max(novelty.get(b - GRID, 0.0), novelty.get(b + GRID, 0.0))
    ]
    # no section over MAX_SECTION bars: split the long ones at their strongest point
    while True:
        edges = [0, *chosen, bars]
        long = [
            (a, b) for a, b in zip(edges, edges[1:], strict=False) if b - a > MAX_SECTION + lead
        ]
        if not long:
            return chosen
        a, b = long[0]
        inside = [g for g in grid if a + GRID <= g <= min(b - GRID, a + MAX_SECTION + lead)]
        if not inside:
            return chosen
        # at equal novelty, a line further along and on eight bars is the likelier one
        best = max(inside, key=lambda g: (novelty[g] + (0.02 if (g - lead) % 8 == 0 else 0), g))
        chosen = sorted([*chosen, best])


def guess_sections(audio: np.ndarray, sr: int, bars: int, lead: int = 0) -> list[dict[str, Any]]:
    """Sections covering exactly `bars` bars, as {id, kind, bars, name}. `lead` is how many bars at
    the front hold only the lead-in before the first downbeat; they belong to the first section."""
    feats, loud = bar_features(audio, sr, bars)
    edges = [0, *_boundaries(feats, lead), bars]
    spans = list(zip(edges, edges[1:], strict=False))
    # the lead-in bars say nothing about what the first section sounds like
    heard = [(max(a, lead) if b > lead else a, b) for a, b in spans]
    means = [feats[a:b].mean(axis=0) for a, b in heard]
    levels = [float(loud[a:b].mean()) for a, b in heard]

    clusters: list[list[int]] = []
    for i, m in enumerate(means):
        for group in clusters:
            if np.linalg.norm(m - means[group[0]]) < ALIKE:
                group.append(i)
                break
        else:
            clusters.append([i])
    kinds = ["verse"] * len(spans)
    repeated = [g for g in clusters if len(g) >= 2]
    if repeated:
        hook = max(repeated, key=lambda g: (len(g), np.mean([levels[i] for i in g])))
        for i in hook:
            kinds[i] = "hook"
    if len(spans) > 1:
        if spans[0][1] - lead <= 16 and levels[0] < QUIETER * levels[1]:
            kinds[0] = "intro"
    if len(spans) > 2:
        kinds[-1] = "outro"
    return [
        {"id": new_id(), "kind": kind, "bars": b - a, "name": ""}
        for kind, (a, b) in zip(kinds, spans, strict=True)
    ]
