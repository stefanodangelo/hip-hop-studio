import numpy as np
import pytest
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.arrangement import template
from hiphop_studio.beat_switch import SwitchSpec, join_on_bar_line, switch_brief
from hiphop_studio.brief import Brief
from hiphop_studio.fx import Timeline
from hiphop_studio.regions import Region, bar_sample, window_for
from hiphop_studio.tempomap import TempoMap

from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess
from .test_studio_api import read_take

SR = 44100


@pytest.fixture
def ctx(settings, ace_engine, comfy_engine, ace_app):
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as c:
        yield c, ace_app


def full_song(client):
    sid = client.post("/api/projects", json={"title": "Switch", "subgenre": "trap"}).json()["id"]
    a = template("standard_64").model_dump()
    assert client.put(f"/api/projects/{sid}/arrangement", json=a).status_code == 200
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    return sid, wait_ok(client, sid)["takes"][0]


def switch(client, sid, take_id, **body):
    return client.post(f"/api/projects/{sid}/takes/{take_id}/beat-switch", json=body)


# -- the tempo map ---------------------------------------------------------------------------------
def test_one_tempo_gives_exactly_the_old_bar_lines():
    m = TempoMap.uniform(140, 64)
    for n in (1_000_003, 5_000_000):
        for bar in (1, 2, 9, 33, 65):
            assert bar_sample(bar, n, m) == bar_sample(bar, n, 64) == round((bar - 1) * n / 64)
    tl, plain = Timeline(5_000_000, 64, SR, m), Timeline(5_000_000, 64, SR)
    assert [tl.beat(b) for b in range(0, 257, 7)] == [plain.beat(b) for b in range(0, 257, 7)]


def test_a_switch_changes_the_length_of_the_bars_after_it():
    m = TempoMap.uniform(140, 64).with_switch(37, 90)
    assert m.to_list() == [[1, 140.0], [37, 90.0]]
    assert (
        m.bpm_at(36) == 140 and m.bpm_at(37) == 90 and m.bar_seconds(40) == pytest.approx(240 / 90)
    )
    assert m.start_s(37) == pytest.approx(36 * 240 / 140)
    assert m.total_s == pytest.approx(36 * 240 / 140 + 28 * 240 / 90)
    assert m.segment(10) == (1, 36) and m.segment(37) == (37, 64) and m.segment(64) == (37, 64)
    assert m.switches_in(30, 36) == [] and m.switches_in(36, 37) == [37]
    assert m.beat_s(36 * 4) == pytest.approx(m.start_s(37))
    assert m.beat_s(37 * 4 + 2) == pytest.approx(m.start_s(38) + 0.5 * 240 / 90)
    assert m.beat_s(64 * 4) == pytest.approx(m.total_s)
    n = 3_000_000
    assert bar_sample(37, n, m) == round(m.start_s(37) / m.total_s * n)
    # same tempo again is no switch; a later switch replaces whatever followed
    assert TempoMap.uniform(140, 64).with_switch(37, 140).uniform_bpm == 140
    assert m.with_switch(20, 100).to_list() == [[1, 140.0], [20, 100.0]]


def test_a_bad_tempo_map_is_refused():
    with pytest.raises(ValueError):
        TempoMap(((2, 140.0),), 8)
    with pytest.raises(ValueError):
        TempoMap(((1, 140.0), (9, 90.0)), 8)


def test_regions_may_not_cross_a_switch_and_windows_stop_at_it():
    m = TempoMap.uniform(140, 64).with_switch(37, 90)
    with pytest.raises(ValueError, match="cross the beat switch at bar 37"):
        window_for(Region(35, 38), 64, tempo=m)
    w = window_for(Region(37, 40), 64, tempo=m)
    assert (w.start, w.end) == (37, 41)  # no context from the old beat
    w = window_for(Region(33, 36), 64, tempo=m)
    assert (w.start, w.end) == (32, 36)


def test_the_join_is_a_cut_on_the_bar_line_with_no_click():
    t = np.arange(SR * 2) / SR
    old = (0.5 * np.sin(2 * np.pi * 220 * t))[:, None].repeat(2, 1).astype("float32")
    new = (0.5 * np.sin(2 * np.pi * 330 * t))[:, None].repeat(2, 1).astype("float32")
    at = 40_001
    out = join_on_bar_line(old, new, at, SR)
    assert len(out) == at + len(new)
    assert np.array_equal(
        out[: at - 400], old[: at - 400]
    )  # the old beat is untouched but its tail
    assert np.array_equal(out[at + 100 :], new[100:])
    assert abs(float(out[at - 1, 0])) < 0.02 and abs(float(out[at, 0])) < 0.05
    assert np.abs(np.diff(out[:, 0])).max() < 0.08  # no jump bigger than the tones' own slope


# -- the Brief for the second beat -----------------------------------------------------------------
def test_the_second_beat_takes_the_new_subgenre_and_keeps_the_rest():
    base = Brief(
        subgenre="trap", seed=11, notes="x", harmony={"lock": True, "progression": "andalusian"}
    )
    b = switch_brief(base, SwitchSpec(bar=37, subgenre="boom_bap"))
    assert b.subgenre == "boom_bap" and b.bpm == 90 and b.key_root == "D" and b.seed == 11
    assert b.sample.mode == "none" and b.vocals.layers == []
    k = switch_brief(base, SwitchSpec(bar=37, key_root="C"))
    assert k.subgenre == "trap" and k.bpm == base.bpm and k.key_root == "C" and k.harmony.lock
    # a major key cannot keep a minor progression: the lock is dropped, not an error
    m = switch_brief(base, SwitchSpec(bar=37, key_colour="soulful_major"))
    assert m.harmony.lock is False and not m.is_minor


# -- the whole flow ----------------------------------------------------------------------------------
def test_a_beat_switch_at_bar_37_joins_cleanly_across_a_tempo_change(ctx):
    client, app = ctx
    sid, base = full_song(client)
    drums0, sr = read_take(client, sid, base, "drums")
    music0, _ = read_take(client, sid, base, "music")
    n0 = len(drums0)
    assert base["bars"] == 64 and not base["tempo_map"]

    r = switch(client, sid, base["id"], bar=37, subgenre="boom_bap")
    assert r.status_code == 202, r.text
    song = wait_ok(client, sid)
    take = next(t for t in song["takes"] if t["parent"] == base["id"])
    assert take["status"] == "ok", take["error"]
    assert take["tempo_map"] == [[1, 140.0], [37, 90.0]] and take["bars"] == 64
    assert take["edit"]["kind"] == "beat_switch" and take["edit"]["start_bar"] == 37
    assert take["edit"]["switch"] == {
        "subgenre": "boom_bap",
        "bpm": 90,
        "key": "D minor",
        "feel": "normal",
    }

    # the engine was asked for the new beat: 28 bars at 90 BPM, plus the spare bar
    sent = [
        f for f in app.state.fake["submitted"] if f.get("task_type", "text2music") == "text2music"
    ][-1]
    assert float(sent["bpm"]) == 90 and float(sent["audio_duration"]) == pytest.approx(
        29 * 240 / 90, abs=0.05
    )
    assert "boom bap" in sent["prompt"]

    drums1, _ = read_take(client, sid, take, "drums")
    music1, _ = read_take(client, sid, take, "music")
    at = bar_sample(37, n0, TempoMap.uniform(140, 64))
    nb = round(28 * 240 / 90 * sr)
    assert len(drums1) == at + nb and len(music1) == len(drums1)
    # the join sits on the new take's bar 37 line, to within a couple of samples
    tempo = TempoMap.from_list(take["tempo_map"], 140, 64)
    assert abs(bar_sample(37, len(drums1), tempo) - at) <= 2
    assert take["analysis"]["join_sample"] == at
    # bars 1 to 36 are the parent's, sample for sample, up to the 5 ms fade at the line
    fade = int(sr * 0.005) + 2
    assert np.array_equal(drums1[: at - fade], drums0[: at - fade])
    assert np.array_equal(music1[: at - fade], music0[: at - fade])
    # the new beat is not the old one
    assert not np.allclose(
        drums1[at + 1000 : at + 40000], drums0[at + 1000 : at + 40000], atol=1e-3
    )
    # no click: nothing jumps more than the material does elsewhere
    mix = drums1 + music1
    typical = np.abs(np.diff(mix[:at, 0])).max()
    assert np.abs(np.diff(mix[at - 200 : at + 200, 0])).max() <= max(typical * 1.5, 0.35)
    # the second beat was checked on its own
    assert take["analysis"]["key_check_b"]["wanted"] == "D minor"
    assert take["analysis"]["grid_b"]["locked"] in (True, False)


def test_edits_after_a_switch_use_the_new_tempo_and_stay_inside_their_beat(ctx):
    client, app = ctx
    sid, base = full_song(client)
    switch(client, sid, base["id"], bar=37, subgenre="boom_bap")
    song = wait_ok(client, sid)
    take = next(t for t in song["takes"] if t["parent"] == base["id"])

    crossing = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/edit",
        json={
            "preset": "free_text",
            "prompt": "more swing",
            "start_bar": 35,
            "end_bar": 38,
            "lanes": ["drums"],
            "count": 1,
        },
    )
    assert (
        crossing.status_code == 409
        and "cross the beat switch at bar 37" in crossing.json()["detail"]
    )

    ok = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/edit",
        json={"preset": "harder_drums", "start_bar": 40, "end_bar": 43, "count": 1},
    )
    assert ok.status_code == 202, ok.text
    wait_ok(client, sid)
    sent = [f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"][-1]
    bar = 240 / 90
    assert float(sent["bpm"]) == 90
    assert float(sent["repainting_start"]) == pytest.approx(bar, abs=0.02)  # one bar of context
    assert float(sent["repainting_end"]) == pytest.approx(5 * bar, abs=0.02)

    song = client.get(f"/api/projects/{sid}").json()
    child = next(t for t in song["takes"] if t["parent"] == take["id"])
    assert child["status"] == "ok" and child["tempo_map"] == take["tempo_map"]

    # copying a bar range from before the switch onto one after it is refused
    r = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/copy",
        json={"source_start": 5, "target_start": 45, "bars": 4},
    )
    assert r.status_code == 409 and "different tempos" in r.json()["detail"]


def test_events_after_a_switch_land_on_the_new_bar_lines(ctx):
    client, _ = ctx
    sid, base = full_song(client)
    switch(client, sid, base["id"], bar=37, subgenre="boom_bap")
    song = wait_ok(client, sid)
    take = next(t for t in song["takes"] if t["parent"] == base["id"])
    arr = song["arrangement"]
    arr["events"] = [
        {
            "id": "stop1",
            "type": "beat_stop",
            "bar": 41,
            "beat": 1,
            "length_beats": 4,
            "stems": ["drums", "music"],
        }
    ]
    assert client.put(f"/api/projects/{sid}/arrangement", json=arr).status_code == 200
    song = client.get(f"/api/projects/{sid}").json()
    stored = client.app.state.store.load(sid)
    rendered, sr = client.app.state.studio.renderer.rendered(stored, stored.take(take["id"]))
    n = len(rendered.mix)
    tempo = TempoMap.from_list(take["tempo_map"], 140, 64)
    s, e = bar_sample(41, n, tempo), bar_sample(42, n, tempo)
    assert np.abs(rendered.mix[s + 200 : e - 200]).max() == 0.0
    assert np.abs(rendered.mix[s - int(sr * 0.5) : s - 400]).max() > 0.01
    assert np.abs(rendered.mix[e + 400 : e + int(sr * 0.5)]).max() > 0.01
    # the stop is one bar of the NEW tempo long, not of the old one
    assert (e - s) / sr == pytest.approx(240 / 90, abs=0.01)


def test_a_key_only_switch_keeps_one_tempo(ctx):
    client, _ = ctx
    sid, base = full_song(client)
    r = switch(client, sid, base["id"], bar=37, key_root="C")
    assert r.status_code == 202
    take = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == base["id"])
    assert take["status"] == "ok" and take["tempo_map"] is None
    assert take["edit"]["switch"]["key"] == "C minor" and take["edit"]["switch"]["bpm"] == 140
    drums, sr = read_take(client, sid, take, "drums")
    assert len(drums) == len(read_take(client, sid, base, "drums")[0])


def test_bad_switches_are_refused(ctx):
    client, _ = ctx
    sid, base = full_song(client)
    assert switch(client, sid, base["id"], bar=1, subgenre="boom_bap").status_code == 422
    assert switch(client, sid, base["id"], bar=65, subgenre="boom_bap").status_code == 409
    nothing = switch(client, sid, base["id"], bar=37)
    assert nothing.status_code == 409 and "pick a new subgenre" in nothing.json()["detail"]
    assert switch(client, sid, "t99999999", bar=37, subgenre="boom_bap").status_code == 404
    bad = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/beat-switch", json={"bar": 40, "bpm": 500}
    )
    assert bad.status_code == 422


def test_the_arrangement_event_points_to_the_studio(ctx):
    client, _ = ctx
    sid, _ = full_song(client)
    arr = template("standard_64").model_dump()
    arr["events"] = [{"id": "x", "type": "beat_switch", "bar": 37}]
    r = client.put(f"/api/projects/{sid}/arrangement", json=arr)
    assert r.status_code == 422 and "lives in the Studio" in r.json()["detail"]
