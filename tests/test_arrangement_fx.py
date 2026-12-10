import numpy as np
import pytest
from pydantic import ValidationError

from hiphop_studio.arrangement import (
    SUPPORTED_EVENTS,
    Arrangement,
    Event,
    Section,
    default_arrangement,
    template,
)
from hiphop_studio.fx import Timeline, apply_events, mute, synth_riser
from hiphop_studio.gridlock import conform, estimate_grid
from hiphop_studio.render import loudness_gain_db, render, stems_zip
from hiphop_studio.stems import split_drums_music

from .synth import SR, beat, lanes

BPM, BARS = 140, 64


# --- arrangement model ---------------------------------------------------------------------------
def test_standard_template_is_64_bars_with_the_expected_sections():
    a = default_arrangement()
    assert a.total_bars == 64
    assert [s.kind for s in a.sections] == [
        "intro",
        "hook",
        "verse",
        "hook",
        "verse",
        "hook",
        "outro",
    ]
    ranges = a.section_ranges()
    assert ranges[0][1:] == (1, 4) and ranges[-1][1:] == (61, 64)
    assert template("short_32").total_bars == 32 and template("loop_16").total_bars == 16


def test_event_defaults_and_validation():
    assert Event(type="beat_stop", bar=9).length_beats == 4
    f = Event(type="filter", bar=1)
    assert (f.direction, f.length_bars) == ("in", 4)
    assert Event(type="drop_out", bar=8, beat=3).beat == 1
    with pytest.raises(ValidationError, match="2, 4 or 8"):
        Event(type="beat_stop", bar=1, length_beats=3)
    with pytest.raises(ValidationError, match="tag needs"):
        Event(type="producer_tag", bar=1)
    with pytest.raises(ValidationError):
        Event(type="beat_stop", bar=0)
    with pytest.raises(ValidationError):
        Event(type="nonsense", bar=1)


def test_spans_and_problems():
    a = default_arrangement()
    a.events = [
        Event(id="a", type="beat_stop", bar=9, beat=3, length_beats=2),
        Event(id="b", type="riser", bar=9, length_bars=2),
        Event(id="c", type="beat_stop", bar=64, beat=3, length_beats=8),
        Event(id="d", type="riser", bar=1, length_bars=1),
    ]
    assert a.events[0].span_beats() == (34, 36)
    assert a.events[1].span_beats() == (24, 32)  # ends where bar 9 starts
    problems = a.problems()
    assert any("bar 64" in p and "past the end" in p for p in problems)
    assert any("bar 1" in p and "not enough bars" in p for p in problems)
    assert len(problems) == 2


def test_only_r2_events_are_supported_now():
    assert SUPPORTED_EVENTS == {
        "beat_stop",
        "drop_out",
        "only_808",
        "filter",
        "riser",
        "producer_tag",
    }


def test_section_bounds():
    with pytest.raises(ValidationError):
        Section(kind="verse", bars=0)
    assert Arrangement(sections=[]).problems() == []


# --- grid lock -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "real_bpm,offset", [(138.0, 0.23), (143.0, 0.05), (140.0, 0.0), (137.5, 1.1)]
)
def test_grid_lock_puts_bar_one_at_zero_and_fixes_length(real_bpm, offset):
    audio = beat(real_bpm, 16, offset)
    info = estimate_grid(audio.mean(axis=1), SR, BPM)
    assert info.locked and info.est_bpm == pytest.approx(real_bpm, abs=0.2)
    out = conform(audio, SR, info, 16)
    assert len(out) == round(16 * 240 / BPM * SR)
    # after locking, the grid estimate sits on a bar line (within one analysis frame)
    again = estimate_grid(out.mean(axis=1), SR, BPM)
    bar = 240 / BPM
    off = min(again.offset_s % bar, bar - again.offset_s % bar)
    assert off < 0.03 and again.est_bpm == pytest.approx(BPM, abs=0.15)


def test_grid_lock_reports_silence_and_unsteady_audio():
    info = estimate_grid(np.zeros(SR * 10), SR, BPM)
    assert not info.locked and info.notes
    noise = np.random.default_rng(0).standard_normal(SR * 12) * 0.1
    out = conform(
        np.stack([noise, noise], 1).astype("float32"), SR, estimate_grid(noise, SR, BPM), 4
    )
    assert len(out) == round(4 * 240 / BPM * SR)


def test_conform_pads_short_audio():
    audio = beat(140, 4, 0.0)
    info = estimate_grid(audio.mean(axis=1), SR, BPM)
    out = conform(audio, SR, info, 8)
    assert len(out) == round(8 * 240 / BPM * SR) and any("shorter" in n for n in info.notes)


# --- lane split ----------------------------------------------------------------------------------
def test_split_lanes_add_back_to_the_mix_and_separate_roles():
    mix = beat(BPM, 8, 0.0)
    s = split_drums_music(mix, SR)
    assert s.leftover_pct < 1.0
    assert np.abs(s.drums + s.music - mix).max() < 0.02
    assert s.drums.shape == mix.shape
    # the chord pad (220 Hz+) should live in music; the 50 Hz kick body in drums
    spec = lambda a: np.abs(np.fft.rfft(a[: SR * 4, 0]))  # noqa: E731
    freqs = np.fft.rfftfreq(SR * 4, 1 / SR)
    band = lambda a, lo, hi: spec(a)[(freqs > lo) & (freqs < hi)].sum()  # noqa: E731
    assert band(s.drums, 40, 100) > 3 * band(s.music, 40, 100)
    assert band(s.music, 400, 500) > 3 * band(s.drums, 400, 500)


# --- event FX: every event lands on its bar --------------------------------------------------------
def tl_for(ln):
    return Timeline(len(ln["drums"]), BARS, SR)


def rms(x):
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


def test_beat_stop_is_silent_exactly_between_its_bar_lines():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    e = Event(type="beat_stop", bar=17, length_beats=8)  # two whole bars: 17 and 18
    out = apply_events(ln, [e], tl)
    s, t = tl.bar_start(17), tl.bar_start(19)
    for lane in ("drums", "music"):
        assert not out[lane][s:t].any()
        assert np.array_equal(out[lane][: s - int(SR * 0.01)], ln[lane][: s - int(SR * 0.01)])
        assert np.array_equal(out[lane][t + int(SR * 0.01) :], ln[lane][t + int(SR * 0.01) :])
        assert out[lane][s - int(SR * 0.4) : s].any() and out[lane][t : t + 1000].any()


def test_half_bar_stop_on_beat_three():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    out = apply_events(ln, [Event(type="beat_stop", bar=8, beat=3, length_beats=2)], tl)
    s, t = tl.beat(7 * 4 + 2), tl.beat(7 * 4 + 4)
    assert (
        t == tl.bar_start(9)
        and not out["music"][s:t].any()
        and out["music"][t + 100 : t + 400].any()
    )


def test_stop_can_target_one_lane():
    ln = lanes(BPM, BARS)
    out = apply_events(ln, [Event(type="beat_stop", bar=5, stems=["drums"])], tl_for(ln))
    s, t = tl_for(ln).bar_start(5), tl_for(ln).bar_start(6)
    assert not out["drums"][s:t].any() and np.array_equal(out["music"], ln["music"])


def test_drop_out_removes_drums_for_one_bar_and_keeps_the_music():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    out = apply_events(ln, [Event(type="drop_out", bar=24)], tl)
    s, t = tl.bar_start(24), tl.bar_start(25)
    assert not out["drums"][s:t].any()
    assert np.array_equal(out["music"], ln["music"])
    assert rms(out["drums"][t + 200 : t + 20000]) > 0


def test_drop_out_can_keep_the_808():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    out = apply_events(ln, [Event(type="drop_out", bar=24, keep_808=True)], tl)
    s, t = tl.bar_start(24), tl.bar_start(25)
    seg = out["drums"][s + 2000 : t - 2000, 0]
    assert 0 < rms(seg) < rms(ln["drums"][s + 2000 : t - 2000, 0])  # kick body stays, hats go
    win = np.hanning(len(seg))
    spec = np.abs(np.fft.rfft(seg * win))
    ref = np.abs(np.fft.rfft(ln["drums"][s + 2000 : t - 2000, 0] * win))
    f = np.fft.rfftfreq(len(seg), 1 / SR)
    assert spec[f > 1000].sum() < 0.1 * ref[f > 1000].sum()  # hats gone
    assert spec[f < 200].sum() > 0.5 * ref[f < 200].sum()  # kick body stays


def test_only_808_keeps_lows_and_mutes_the_music():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    out = apply_events(ln, [Event(type="only_808", bar=33, length_bars=2)], tl)
    s, t = tl.bar_start(33), tl.bar_start(35)
    assert not out["music"][s:t].any()
    assert rms(out["drums"][s + 2000 : t - 2000]) > 0


def test_intro_filter_opens_over_its_bars():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    out = apply_events(
        ln, [Event(type="filter", bar=1, length_bars=4, direction="in", cutoff_hz=400)], tl
    )

    def high(x, a, b):
        seg = x[a:b, 0]
        spec = np.abs(np.fft.rfft(seg))
        f = np.fft.rfftfreq(len(seg), 1 / SR)
        return spec[f > 1500].sum() / (
            np.abs(np.fft.rfft(ln["music"][a:b, 0]))[f > 1500].sum() + 1e-9
        )

    b1, b2, b3, b4, b5 = (tl.bar_start(i) for i in (1, 2, 3, 4, 5))
    bars = [high(out["music"], a, b) for a, b in ((b1, b2), (b2, b3), (b3, b4), (b4, b5))]
    assert bars == sorted(bars) and bars[0] < 0.25 and bars[-1] > 0.5  # closed first, open last
    assert np.array_equal(out["music"][tl.bar_start(6) :], ln["music"][tl.bar_start(6) :])
    assert np.array_equal(out["drums"], ln["drums"])


def test_filter_out_closes():
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    out = apply_events(ln, [Event(type="filter", bar=9, length_bars=2, direction="out")], tl)
    a, m, b = tl.bar_start(9), tl.bar_start(10), tl.bar_start(11)

    def hf(x):
        return np.abs(np.fft.rfft(x[:, 0]))[np.fft.rfftfreq(len(x), 1 / SR) > 1500].sum()

    assert hf(out["music"][a:m]) > hf(out["music"][m:b]) * 2


@pytest.mark.parametrize("kind", ["riser", "reverse_cymbal"])
def test_riser_ends_on_the_bar_line(kind):
    ln = lanes(BPM, BARS)
    tl = tl_for(ln)
    e = Event(type="riser", bar=33, length_bars=2, riser_kind=kind)
    out = apply_events(ln, [e], tl)
    s, t = tl.bar_start(31), tl.bar_start(33)
    diff = out["music"] - ln["music"]
    assert not diff[: s - 1].any() and not diff[t + 10 :].any()
    assert rms(diff[t - 8000 : t - 200]) > rms(diff[s : s + 8000])  # builds up
    assert np.array_equal(out["drums"], ln["drums"])


def test_riser_is_repeatable():
    ln = lanes(BPM, 16)
    e = Event(id="deadbeef", type="riser", bar=9, length_bars=1)
    tl = Timeline(len(ln["drums"]), 16, SR)
    a, b = apply_events(ln, [e], tl), apply_events(ln, [e], tl)
    assert np.array_equal(a["music"], b["music"])


def test_producer_tag_is_mixed_at_its_bar():
    ln = lanes(BPM, 16)
    tl = Timeline(len(ln["drums"]), 16, SR)
    tag = np.full((SR // 2, 2), 0.5, dtype="float32")
    out = apply_events(
        ln,
        [Event(type="producer_tag", bar=5, asset="tag.wav", gain_db=-6)],
        tl,
        assets={"tag.wav": tag},
    )
    s = tl.bar_start(5)
    d = out["music"] - ln["music"]
    assert not d[: s - 1].any() and d[s : s + SR // 2].mean() == pytest.approx(
        0.5 * 10 ** (-6 / 20), abs=1e-4
    )
    assert not d[s + SR // 2 :].any()


def test_inputs_are_not_modified_and_mute_handles_edges():
    ln = lanes(BPM, 8)
    before = {k: v.copy() for k, v in ln.items()}
    apply_events(
        ln, [Event(type="beat_stop", bar=1, length_beats=8)], Timeline(len(ln["drums"]), 8, SR)
    )
    assert all(np.array_equal(before[k], ln[k]) for k in ln)
    x = np.ones((1000, 2), dtype="float32")
    mute(x, -50, 20, SR)
    mute(x, 990, 5000, SR)
    assert not x[:20].any() and not x[990:].any()
    assert synth_riser(10, SR, "riser", np.random.default_rng(0)).shape == (10,)


# --- render, loudness, zip --------------------------------------------------------------------------
def test_render_normalises_loudness_and_keeps_the_peak_under_the_ceiling():
    ln = lanes(BPM, 16)
    r = render(ln, [], 16, SR)
    assert r.report["peak_db"] <= -1.0 + 0.1 and r.report["gain_db"] != 0
    quiet = {k: v * 0.01 for k, v in ln.items()}
    g, lufs = loudness_gain_db(quiet["drums"] + quiet["music"], SR)
    assert g > 10 and lufs < -40
    assert loudness_gain_db(np.zeros((SR, 2), dtype="float32"), SR) == (0.0, None)
    plain = render(ln, [], 16, SR, normalise=False)
    assert plain.report["gain_db"] == 0


def test_lanes_sum_to_the_mix_after_events_and_gain():
    ln = lanes(BPM, 16)
    r = render(ln, [Event(type="beat_stop", bar=5)], 16, SR)
    assert np.abs(r.lanes["drums"] + r.lanes["music"] - r.mix).max() < 1e-5


def test_stems_zip_has_mix_stems_and_song_json():
    import io
    import zipfile

    import soundfile as sf

    ln = lanes(BPM, 8)
    r = render(ln, [], 8, SR)
    z = zipfile.ZipFile(io.BytesIO(stems_zip(r, SR, '{"a": 1}', "night-shift-take-1")))
    names = z.namelist()
    assert "night-shift-take-1-mix.wav" in names and "song.json" in names
    assert (
        "stems/night-shift-take-1-drums-808.wav" in names
        and "stems/night-shift-take-1-music.wav" in names
    )
    infos = [sf.info(io.BytesIO(z.read(n))) for n in names if n.endswith(".wav")]
    assert len({i.frames for i in infos}) == 1 and infos[0].subtype == "PCM_24"


# --- the R2 acceptance case --------------------------------------------------------------------------
def test_64_bar_song_with_intro_filter_two_stops_and_a_drop_out():
    """R2 "done when": every event plays on its bar."""
    ln = lanes(BPM, BARS)
    a = default_arrangement()
    a.events = [
        Event(type="filter", bar=1, length_bars=4, direction="in"),
        Event(
            type="beat_stop", bar=16, beat=3, length_beats=2
        ),  # half-bar stop into the first verse
        Event(type="drop_out", bar=40),
        Event(type="beat_stop", bar=63, beat=1, length_beats=4),  # one-bar stop before the outro
    ]
    assert a.problems() == []
    r = render(ln, a.events, a.total_bars, SR, normalise=False)
    tl = Timeline(len(ln["drums"]), a.total_bars, SR)
    for lane in ("drums", "music"):
        assert not r.lanes[lane][tl.beat(15 * 4 + 2) : tl.bar_start(17)].any()
        assert not r.lanes[lane][tl.bar_start(63) : tl.bar_start(64)].any()
    assert not r.lanes["drums"][tl.bar_start(40) : tl.bar_start(41)].any()
    assert r.lanes["music"][tl.bar_start(40) : tl.bar_start(41)].any()
    # nothing else moved: bars 20 to 30 are untouched
    s, t = tl.bar_start(20), tl.bar_start(30)
    assert np.array_equal(r.lanes["drums"][s:t], ln["drums"][s:t])
    assert np.array_equal(r.lanes["music"][s:t], ln["music"][s:t])
    assert r.mix.shape == ln["drums"].shape
