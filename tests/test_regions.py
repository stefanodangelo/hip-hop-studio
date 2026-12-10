import numpy as np
import pytest

from hiphop_studio.regions import (
    MAX_REGION_BARS,
    Region,
    bar_sample,
    level_gain,
    measure_shift,
    shift_audio,
    splice,
    window_for,
)

from .synth import beat

SR = 48000


def test_region_checks():
    Region(5, 12).check(64)
    assert Region(5, 12).bars == 8
    for bad in (Region(0, 4), Region(9, 8), Region(60, 70), Region(1, MAX_REGION_BARS + 1)):
        with pytest.raises(ValueError):
            bad.check(64)


def test_window_adds_one_bar_of_context_and_stops_at_the_song_ends():
    assert window_for(Region(9, 16), 64) == Region(8, 17)
    assert window_for(Region(1, 4), 64) == Region(1, 5)
    assert window_for(Region(61, 64), 64) == Region(60, 64)


def test_bar_samples_agree_with_the_event_timeline():
    from hiphop_studio.fx import Timeline

    tl = Timeline(1_234_567, 64, SR)
    for bar in (1, 2, 9, 33, 64, 65):
        assert bar_sample(bar, 1_234_567, 64) == tl.bar_start(bar)


def test_splice_keeps_old_audio_exactly_outside_the_crossfades():
    old = np.random.default_rng(1).normal(0, 0.1, (SR * 4, 2)).astype("float32")
    new = np.full((SR * 2, 2), 0.5, dtype="float32")  # window: seconds 1 to 3
    s, e = int(SR * 1.5), int(SR * 2.5)
    out = splice(old, new, SR, s, e, SR)
    half = int(SR * 0.024 / 2) + 2
    assert np.array_equal(out[: s - half], old[: s - half])
    assert np.array_equal(out[e + half :], old[e + half :])
    assert np.allclose(out[s + half : e - half], 0.5)


def test_crossfade_is_smooth_between_two_steady_signals():
    t = np.arange(SR * 4) / SR
    old = np.stack([0.3 * np.sin(2 * np.pi * 110 * t)] * 2, axis=1).astype("float32")
    new = np.full((SR * 2, 2), 0.5, dtype="float32")
    s, e = int(SR * 1.5), int(SR * 2.5)
    out = splice(old, new, SR, s, e, SR)
    assert np.abs(np.diff(out[:, 0])).max() < 0.05  # no step anywhere, including both edges


def test_splice_without_context_at_the_song_start_has_no_fade_there():
    old = np.zeros((SR * 2, 2), dtype="float32")
    new = np.ones((SR, 2), dtype="float32")
    out = splice(old, new, 0, 0, SR, SR)
    assert out[0, 0] == 1.0 and out[SR - 1000, 0] == 1.0 and out[SR + 5000, 0] == 0.0


def test_timing_error_is_measured_and_corrected():
    x = beat(140, 8, offset=0.0, sr=SR)
    for ms in (-30, -7, 0, 12, 40):
        late = shift_audio(x, int(SR * ms / 1000))
        lag, corr = measure_shift(x, late, SR)
        assert lag == pytest.approx(ms / 1000, abs=0.0015) and corr > 0.5
        fixed = shift_audio(late, -int(round(lag * SR)))
        assert np.abs(fixed[SR : SR * 3] - x[SR : SR * 3]).max() < 0.2


def test_unrelated_audio_has_no_match():
    a = beat(140, 8, offset=0.0, sr=SR)
    b = np.random.default_rng(0).normal(0, 0.1, a.shape).astype("float32")
    _, corr = measure_shift(a, b, SR)
    assert corr < 0.35


def test_level_match_is_limited():
    x = np.ones((1000, 2), dtype="float32") * 0.1
    assert level_gain(x, x * 0.5) == pytest.approx(2.0)
    assert level_gain(x, x * 0.01) == pytest.approx(2.0)  # clamped
    assert level_gain(x, x * 10) == pytest.approx(0.5)
    assert level_gain(np.zeros((10, 2), dtype="float32"), x) == 1.0
