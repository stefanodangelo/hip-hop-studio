"""Is a song recorded on this beat, and where does it sit?

A rapper's song made on the exported beat contains that beat's own waveform, so the two can be
compared sample for sample, which is far surer than comparing tempo or rhythm: another beat at the
same BPM looks alike in rhythm but does not correlate at all. The whole files give the offset; then
each few bars are checked against it, to catch a version with a part cut out or added."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

LOW_SR = 11025  # the search runs at this rate; the offset is then refined at the full one
MATCH = 0.25  # correlation of a stretch that has this beat in it (voices on top lower it)
MIN_SHARE = 0.25  # fewer matching stretches than this: not this beat
MAX_BAD_SHARE = 0.15  # more failing stretches than this, or two in a row: the layout differs
NEAR_PEAK = 0.97  # a looped beat matches at many offsets: among equals, the one nearest the start


@dataclass
class Match:
    status: str  # "on_beat", "layout" or "none"
    offset_s: float  # time in the song = time in the file + offset_s
    score: float  # 0 to 1: the typical correlation of the stretches that match
    share: float  # 0 to 1: how many of the checked stretches match
    bad_at_s: float | None = None  # "layout": song time of the first stretch that does not match


def _low(audio: np.ndarray, sr: int) -> np.ndarray:
    mono = audio.mean(axis=1).astype("float64")
    mono = signal.resample_poly(mono, LOW_SR, sr)
    sos = signal.butter(2, 40.0, btype="high", fs=LOW_SR, output="sos")
    return signal.sosfiltfilt(sos, mono)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    den = float(np.sqrt(np.dot(a, a) * np.dot(b, b)))
    return float(np.dot(a, b)) / den if den > 1e-12 else 0.0


def _lag(song: np.ndarray, file: np.ndarray) -> int:
    """L where file[t] best matches song[t + L], over lags that keep half of the shorter one."""
    c = signal.correlate(song, file, mode="full", method="fft")
    lags = signal.correlation_lags(len(song), len(file), mode="full")
    ea = np.concatenate([[0.0], np.cumsum(song**2)])
    eb = np.concatenate([[0.0], np.cumsum(file**2)])
    start = np.maximum(0, lags)  # overlap in song samples
    stop = np.minimum(len(song), len(file) + lags)
    overlap = stop - start
    need = max(min(len(song), len(file)) // 2, LOW_SR * 4)
    den = np.sqrt((ea[np.maximum(stop, 0)] - ea[np.minimum(start, len(song))]).clip(0) * (
        eb[np.clip(stop - lags, 0, len(file))] - eb[np.clip(start - lags, 0, len(file))]
    ).clip(0))  # fmt: skip
    valid = (overlap >= need) & (den > 1e-9)
    if not valid.any():
        return 0
    # weigh by how much is compared: an offset that leaves the part with the voices outside the
    # overlap would otherwise beat the true one
    share = np.clip(overlap / min(len(song), len(file)), 0.0, 1.0)
    norm = np.where(valid, c / np.maximum(den, 1e-9) * np.sqrt(share), -np.inf)
    peak = float(norm.max())
    near = np.nonzero(norm >= peak * NEAR_PEAK if peak > 0 else norm >= peak)[0]
    first = int(near[np.argmin(np.abs(lags[near]))])
    reach = int(0.02 * LOW_SR)  # climb to the top of the peak we landed on
    lo = max(0, first - reach)
    return int(lags[lo + int(np.argmax(norm[lo : first + reach + 1]))])


def _refine(song: np.ndarray, file: np.ndarray, sr: int, offset: int) -> int:
    """The offset in full-rate samples, from a stretch out of the middle of the overlap."""
    a, b = max(0, offset), min(len(song), len(file) + offset)
    n = min(b - a, 10 * sr)
    if n < sr:
        return offset
    mid = (a + b - n) // 2
    reach = int(np.ceil(sr / LOW_SR)) * 2
    piece = song[mid : mid + n].mean(axis=1)
    best, at = -2.0, offset
    for k in range(offset - reach, offset + reach + 1):
        lo = mid - k
        if lo < 0 or lo + n > len(file):
            continue
        c = _corr(piece, file[lo : lo + n].mean(axis=1))
        if c > best:
            best, at = c, k
    return at


def find(song: np.ndarray, file: np.ndarray, sr: int, window_s: float) -> Match:
    """Compare `file` with `song` (the version's mix without vocals), both (samples, channels) at
    `sr`. `window_s` is how long the checked stretches are, a few bars."""
    a, b = _low(song, sr), _low(file, sr)
    if min(len(a), len(b)) < LOW_SR * 8:
        return Match("none", 0.0, 0.0, 0.0)
    lag = _lag(a, b)

    win = max(int(window_s * LOW_SR), LOW_SR * 2)
    loud_file = float(np.sqrt(np.mean(b**2)))
    loud_song = float(np.sqrt(np.mean(a**2)))
    checked: list[tuple[float, float]] = []  # (song time, correlation)
    slack = int(0.002 * LOW_SR) + 1
    # windows over the file, placed on the song at the offset found
    for start in range(max(0, -lag), len(b) - win // 2, win):
        piece = b[start : start + win]
        at = start + lag
        if at < 0 or at >= len(a) - win // 2:
            continue  # before the song starts or after it ends: a count-in or a tail
        piece = piece[: max(0, len(a) - at)]
        there = a[at : at + len(piece)]
        if (
            np.sqrt(np.mean(piece**2)) < 0.05 * loud_file
            or np.sqrt(np.mean(there**2)) < 0.05 * loud_song
        ):
            continue  # silence on either side (a beat stop, a gap) says nothing
        best = max(
            _corr(a[at + d : at + d + len(piece)], piece)
            for d in range(-slack, slack + 1)
            if 0 <= at + d and at + d + len(piece) <= len(a)
        )
        checked.append((at / LOW_SR, best))

    if not checked:
        return Match("none", 0.0, 0.0, 0.0)
    good = [c for _t, c in checked if c >= MATCH]
    share = len(good) / len(checked)
    score = float(np.median(good)) if good else 0.0
    offset = _refine(song, file, sr, int(round(lag * sr / LOW_SR))) / sr
    if share < MIN_SHARE:
        return Match("none", offset, score, share)
    bad = [c < MATCH for _t, c in checked]
    in_a_row = any(x and y for x, y in zip(bad, bad[1:], strict=False))
    if in_a_row or 1.0 - share > MAX_BAD_SHARE:
        first_bad = next(t for t, c in checked if c < MATCH)
        return Match("layout", offset, score, share, first_bad)
    return Match("on_beat", offset, score, share)
