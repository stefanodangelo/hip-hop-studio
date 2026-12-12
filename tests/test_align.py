import numpy as np
import pytest
from scipy import signal

from hiphop_studio import align
from hiphop_studio.projects import ProjectError
from hiphop_studio.tempomap import TempoMap
from hiphop_studio.vocal_import import closest_tempo, lay, place, semitones_between

from .songs import SR, beat_track, lead_in, voice

BPM = 92
BAR = 240 / BPM


@pytest.fixture(scope="module")
def song():
    return beat_track(BPM, plan="abcdacbd", bars_each=4)  # 32 bars


def rapped(mix, start=8 * BAR, end=24 * BAR, amp=0.25):
    return mix + voice(len(mix), start, end, amp)


def find(song, file):
    return align.find(song, file, SR, 4 * BAR)


def test_a_song_on_the_beat_lines_up_at_the_start(song):
    m = find(song, rapped(song))
    assert m.status == "on_beat"
    assert m.offset_s == pytest.approx(0.0, abs=0.001)
    assert m.score > 0.6


@pytest.mark.parametrize("seconds", [3.7, 0.0137])
def test_a_count_in_is_found(song, seconds):
    m = find(song, lead_in(rapped(song), seconds))
    assert m.status == "on_beat"
    assert m.offset_s == pytest.approx(-seconds, abs=0.001)


def test_a_file_that_starts_late_is_found(song):
    m = find(song, rapped(song)[int(5 * SR) :])
    assert m.status == "on_beat"
    assert m.offset_s == pytest.approx(5.0, abs=0.001)


def test_loud_vocals_and_a_louder_master_still_match(song):
    m = find(song, 1.8 * rapped(song, amp=0.4))
    assert m.status == "on_beat" and m.offset_s == pytest.approx(0.0, abs=0.001)


def test_a_loop_matches_at_the_start_not_a_bar_along():
    loop = np.tile(beat_track(BPM, plan="a", bars_each=1), (16, 1))
    m = find(loop, loop + voice(len(loop), 2 * BAR, 10 * BAR))
    assert m.status == "on_beat" and m.offset_s == pytest.approx(0.0, abs=0.001)


def test_a_part_cut_out_is_a_different_layout(song):
    bar = int(round(BAR * SR))
    cut = np.concatenate([song[: 8 * bar], song[16 * bar :]])
    m = find(song, rapped(cut, 0, None))
    assert m.status == "layout"
    assert m.bad_at_s == pytest.approx(8 * BAR, abs=4 * BAR)


def test_another_tempo_does_not_match(song):
    faster = signal.resample_poly(song, 100, 102, axis=0).astype("float32")
    assert find(song, faster).status == "none"


def test_unrelated_audio_does_not_match(song):
    noise = np.random.default_rng(9).normal(0, 0.1, song.shape).astype("float32")
    assert find(song, noise).status == "none"
    assert find(song, voice(len(song))).status == "none"


# -- placing ----------------------------------------------------------------------------------------
TEMPO = TempoMap.uniform(BPM, 16)
N = int(round(TEMPO.total_s * SR))


def clip_of(**where):
    src = np.full((int(8 * BAR * SR), 2), 0.5, dtype="float32")
    base = {"first_beat_s": 0.0, "file_bpm": float(BPM)}
    return place(src, SR, TEMPO, N, **{**base, **where})


def test_a_file_bar_lands_on_the_song_bar_asked_for():
    clip, at, notes = clip_of(dst_bar=5)
    assert at == TEMPO.bar_sample(5, N)
    assert len(clip) == int(8 * BAR * SR) and not notes
    clip, at, _ = clip_of(src_bar=3, dst_bar=5)
    assert at == pytest.approx(TEMPO.bar_sample(3, N), abs=1)


def test_only_some_bars_of_the_file():
    clip, at, _ = clip_of(src_from=3, src_to=4, src_bar=3, dst_bar=9)
    assert at == TEMPO.bar_sample(9, N)
    assert len(clip) == pytest.approx(2 * BAR * SR, abs=2)


def test_what_falls_outside_the_song_is_cut_and_said():
    clip, at, notes = clip_of(dst_bar=1, nudge_ms=-1000)
    assert at == 0 and len(clip) == pytest.approx((8 * BAR - 1) * SR, abs=2)
    assert "before the song starts" in notes[0]
    clip, at, notes = clip_of(dst_bar=13)
    assert at + len(clip) == N and "past the end" in notes[-1]


def test_another_tempo_is_stretched_within_reason():
    clip, _, notes = clip_of(file_bpm=BPM * 0.95)
    assert len(clip) == pytest.approx(8 * BAR * SR * 0.95, rel=0.01)
    assert any("stretched" in x for x in notes)
    with pytest.raises(ProjectError, match="too far apart"):
        clip_of(file_bpm=BPM * 0.7)


def test_replace_or_add():
    lane = np.full((SR, 2), 0.2, dtype="float32")
    clip = np.full((SR // 2, 2), 0.3, dtype="float32")
    mid = SR // 4 + SR // 8
    assert lay(lane, clip, SR // 4, SR, replace=True)[mid, 0] == pytest.approx(0.3)
    assert lay(lane, clip, SR // 4, SR, replace=False)[mid, 0] == pytest.approx(0.5)
    assert lay(lane, clip, SR // 4, SR, replace=True)[0, 0] == pytest.approx(0.2)


def test_keys_and_tempos():
    assert semitones_between("A minor", "C major") == 0
    assert semitones_between("F minor", "G minor") == 2
    assert semitones_between("C minor", "A minor") == -3
    assert closest_tempo(184, 92) == 92
    assert closest_tempo(46, 92) == 92
    assert closest_tempo(90, 92) == 90
