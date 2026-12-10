import numpy as np
import pytest

from hiphop_studio import samples as S
from hiphop_studio.arrangement import Event
from hiphop_studio.brief import SampleSpec
from hiphop_studio.fx import Timeline, apply_events
from hiphop_studio.keycheck import chromagram, estimate_from_chroma

from .synthloop import soul_loop


def spec_for(native=90, bars=2, **kw) -> SampleSpec:
    a, _ = soul_loop(bpm=native)
    info = S.analyse(a)
    base = dict(
        mode="upload", file="sample_x.wav", detected_bpm=info["bpm"], detected_key=info["key"],
        loop_bars=bars, loop_start_s=info["loops"].get(str(bars), 0.0),
    )  # fmt: skip
    return SampleSpec(**{**base, **kw})


@pytest.mark.parametrize("bpm", [70, 90, 120, 140])
def test_tempo_and_key_are_found(bpm):
    a, _ = soul_loop(bpm=bpm)
    info = S.analyse(a)
    assert abs(info["bpm"] - bpm) / bpm < 0.01
    assert info["bpm_confidence"] > 0.5
    assert info["key"] == "A minor" and info["key_confidence"] > 0.5


def test_loop_points_follow_a_silent_lead_in():
    a, _ = soul_loop(bpm=90, lead_in=0.35)
    info = S.analyse(a)
    assert abs(info["loops"]["2"] - 0.342) < 0.03
    assert set(info["loops"]) >= {"1", "2", "4"}


def test_a_tempo_hint_moves_the_loop_points():
    a, _ = soul_loop(bpm=90)
    info = S.analyse(a, bpm_hint=89.0)
    assert info["bpm"] == 89.0


def test_plan_double_time_puts_a_70_bpm_loop_under_140():
    plan = S.make_plan(spec_for(70, 2, time="double"))
    assert plan.song_bpm == 140 and plan.bars_per_loop == 4 and abs(plan.stretch - 1) < 0.01
    assert plan.key == "A minor"


def test_plan_half_time_and_too_short_loops():
    plan = S.make_plan(spec_for(140, 2, time="half"))
    assert plan.song_bpm == 70 and plan.bars_per_loop == 1
    with pytest.raises(S.SampleError, match="less than a bar"):
        S.make_plan(spec_for(140, 1, time="half"))


def test_plan_allows_a_small_stretch_with_a_warning_and_refuses_a_big_one():
    plan = S.make_plan(spec_for(90, 2, bpm=94))
    assert plan.song_bpm == 94 and plan.warnings == ()
    plan = S.make_plan(spec_for(90, 2, bpm=98))
    assert any("stretched" in w for w in plan.warnings)
    with pytest.raises(S.SampleError, match="away from the sample"):
        S.make_plan(spec_for(90, 2, bpm=110))


def test_plan_moves_the_key_with_the_pitch():
    assert S.make_plan(spec_for(90, 2, pitch=3)).key == "C minor"
    assert S.make_plan(spec_for(90, 2, pitch=-2, key="F major")).key == "D# major"


def test_a_tempo_outside_the_range_names_the_fix():
    with pytest.raises(S.SampleError, match="outside"):
        S.make_plan(spec_for(90, 2, time="double", bpm_source=110.0))


def test_time_stretch_and_fit_give_exact_lengths():
    a, _ = soul_loop(bpm=90, repeats=1)
    for n in (len(a) - 3000, len(a) + 5000):
        assert len(S.fit(a, n)) == n
    assert len(S.time_stretch(a, 1.1)) == pytest.approx(len(a) / 1.1, abs=2048)


def test_pitch_shift_keeps_length_and_moves_the_key():
    a, _ = soul_loop(bpm=90, repeats=2)
    up = S.pitch_shift(a, 3)
    assert up.shape == a.shape
    est = estimate_from_chroma(chromagram(up.mean(axis=1), 44100))
    assert est.name == "C minor"


def test_render_loop_is_exactly_the_bars_it_claims():
    spec = spec_for(70, 2, time="double")
    plan = S.make_plan(spec)
    a, _ = soul_loop(bpm=70)
    loop = S.render_loop(a, spec, plan)
    assert len(loop) == round(plan.bars_per_loop * 240 / plan.song_bpm * S.WORK_SR)


def test_render_loop_refuses_a_loop_that_runs_off_the_end():
    spec = spec_for(90, 2, loop_start_s=20.0)
    a, _ = soul_loop(bpm=90, repeats=4)
    with pytest.raises(S.SampleError, match="Move the start"):
        S.render_loop(a, spec, S.make_plan(spec))


def test_no_drums_removes_most_of_the_kick():
    a, _ = soul_loop(bpm=90)
    spec = spec_for(90, 2, clean="none")
    plan = S.make_plan(spec)
    clean = S.render_loop(a, spec_for(90, 2, clean="no_drums"), plan)
    full = S.render_loop(a, spec, plan)
    low = lambda x: float(np.sqrt(np.mean(np.fft.rfft(x[:, 0])[: len(x) // 400] ** 2).real))  # noqa: E731
    assert float(np.sqrt(np.mean(clean**2))) < float(np.sqrt(np.mean(full**2)))
    assert low(clean) <= low(full) * 1.01


SECTIONS = [("intro", 4), ("verse", 8), ("hook", 8), ("verse", 8), ("outro", 4)]


def make_arranged(flip, seed=3, extra=0, bpm=70, time="double"):
    spec = spec_for(bpm, 2, time=time, flip=flip)
    plan = S.make_plan(spec)
    a, _ = soul_loop(bpm=bpm)
    loop = S.render_loop(a, spec, plan)
    return S.arrange(loop, plan, SECTIONS, flip, seed, extra), plan, loop


def test_arrange_is_exactly_the_song_length():
    out, plan, _ = make_arranged("loop", extra=1)
    assert len(out) == round(33 * 240 / plan.song_bpm * S.WORK_SR)
    out, plan, _ = make_arranged("loop")
    assert len(out) == round(32 * 240 / plan.song_bpm * S.WORK_SR)


def test_every_section_restarts_the_loop_on_its_first_bar():
    out, plan, loop = make_arranged("loop")
    bar = 240 / plan.song_bpm * S.WORK_SR
    skip = int(0.02 * S.WORK_SR)
    for first_bar in (0, 4, 12, 20, 28):
        s = int(round(first_bar * bar))
        assert np.allclose(out[s + skip : s + skip + 4000], loop[skip : skip + 4000], atol=1e-5)


def test_reverse_plays_the_loop_backwards():
    out, plan, loop = make_arranged("reverse")
    skip = int(0.02 * S.WORK_SR)
    assert np.allclose(out[skip : skip + 4000], loop[::-1][skip : skip + 4000], atol=1e-5)


def test_chop_resequences_verses_but_not_hooks_and_is_repeatable():
    a, plan, loop = make_arranged("chop", seed=3)
    b, _, _ = make_arranged("chop", seed=3)
    c, _, _ = make_arranged("chop", seed=4)
    assert np.array_equal(a, b) and not np.array_equal(a, c)
    bar = 240 / plan.song_bpm * S.WORK_SR
    n_loop = len(loop)
    hook = a[int(round(12 * bar)) : int(round(12 * bar)) + n_loop]
    assert np.allclose(
        hook[1000:3000], loop[1000:3000], atol=1e-5
    )  # the first pass is the original
    second = int(round(4 * bar)) + n_loop  # verse, second pass
    verse2 = a[second : second + n_loop]
    assert not np.allclose(verse2[:n_loop], loop[:n_loop], atol=1e-3)
    assert float(np.sqrt(np.mean(verse2**2))) == pytest.approx(
        float(np.sqrt(np.mean(loop**2))), rel=0.2
    )  # the same material, in a new order


def test_events_aimed_at_music_also_reach_the_sample_and_instrument_lanes():
    sr, bars = 22050, 8
    n = int(bars * 240 / 100 * sr)
    one = np.full((n, 2), 0.2, dtype="float32")
    lanes = {"drums": one.copy(), "music": one.copy(), "sample": one.copy(), "inst_pad": one.copy()}
    ev = Event(id="aaaaaaaa", type="only_808", bar=3, length_bars=2)
    out = apply_events(lanes, [ev], Timeline(n, bars, sr))
    tl = Timeline(n, bars, sr)
    s, e = tl.bar_start(3), tl.bar_start(5)
    for lane in ("music", "sample", "inst_pad"):
        assert np.max(np.abs(out[lane][s + 100 : e - 100])) == 0.0, lane
        assert np.max(np.abs(out[lane][: s - 200])) > 0.1
    assert np.max(np.abs(out["drums"][s + 100 : e - 100])) > 0.05  # lows stay
