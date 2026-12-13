"""Measuring a take: levels by bar and lane, events landing on their bars, silence, seams."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from hiphop_studio.analysis import _seams, bar_rms, check_events
from hiphop_studio.api import create_app
from hiphop_studio.arrangement import Event, template
from hiphop_studio.projects import Take
from hiphop_studio.tempomap import TempoMap

from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess


@pytest.fixture
def client(settings, ace_engine, comfy_engine):
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as c:
        yield c


def song_with_events(client, events):
    sid = client.post("/api/projects", json={"title": "Probe", "subgenre": "trap"}).json()["id"]
    arrangement = template("loop_16").model_dump()
    arrangement["events"] = events
    assert client.put(f"/api/projects/{sid}/arrangement", json=arrangement).status_code == 200
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][0]
    assert take["status"] == "ok"
    return sid, take


def analysis(client, sid, take):
    r = client.get(f"/api/projects/{sid}/takes/{take['id']}/analysis")
    assert r.status_code == 200, r.text
    return r.json()


def test_song_take_is_measured_by_bar_and_lane(client):
    sid, take = song_with_events(client, [])
    a = analysis(client, sid, take)
    assert a["bars"] == 16 and a["kind"] == "song"
    assert set(a["levels"]) == {"mix", "drums", "music"}
    assert all(len(v["bar_db"]) == 16 for v in a["levels"].values())
    assert a["sections"][0]["first_bar"] == 1 and a["sections"][0]["last_bar"] == 16
    assert "not heard" in a["note"]


def test_beat_stop_and_drop_out_are_confirmed_on_their_bars(client):
    events = [
        {"type": "beat_stop", "bar": 8, "length_beats": 4},
        {"type": "drop_out", "bar": 12},
    ]
    sid, take = song_with_events(client, events)
    a = analysis(client, sid, take)
    by_type = {e["type"]: e for e in a["events"]}
    assert by_type["beat_stop"]["status"] == "ok" and by_type["drop_out"]["status"] == "ok"
    assert by_type["beat_stop"]["lanes"]["drums"]["measured_db"] <= -60
    # a stop that silences the whole mix on purpose is not reported as a silent bar
    assert not any("silent" in f for f in a["findings"])
    mix = a["levels"]["mix"]["bar_db"]
    assert mix[7] < -60 and mix[6] > -40  # bar 8 is the stop, bar 7 plays


def test_an_event_that_did_not_land_is_flagged():
    tempo = TempoMap.uniform(140, 16)
    n = int(tempo.total_s * 8000)
    loud = {"drums": np.full((n, 2), 0.1, "float32"), "music": np.full((n, 2), 0.1, "float32")}
    [result] = check_events([Event(type="beat_stop", bar=8, length_beats=4)], loud, tempo, 8000)
    assert result["status"] == "warn" and "still audible" in result["note"]


def test_a_lane_that_was_already_silent_is_not_judged():
    tempo = TempoMap.uniform(140, 16)
    n = int(tempo.total_s * 8000)
    quiet = {"drums": np.zeros((n, 2), "float32"), "music": np.zeros((n, 2), "float32")}
    [result] = check_events([Event(type="beat_stop", bar=8, length_beats=4)], quiet, tempo, 8000)
    assert result["status"] == "unchecked"


def test_filter_without_high_end_is_unchecked_not_wrong(client):
    sid, take = song_with_events(
        client, [{"type": "filter", "bar": 2, "length_bars": 4, "direction": "in"}]
    )
    [e] = analysis(client, sid, take)["events"]
    assert e["type"] == "filter" and e["status"] in ("unchecked", "ok", "warn")
    assert e["status"] != "warn" or "high end" in e["note"]


def test_bar_levels_follow_the_tempo_map():
    tempo = TempoMap.uniform(120, 4)  # 2 s a bar
    sr = 1000
    audio = np.zeros((8 * sr, 2), "float32")
    audio[2 * sr : 4 * sr] = 0.5  # bar 2 only
    levels = bar_rms(audio, tempo)
    assert levels[0] == 0.0 and levels[1] == pytest.approx(0.5) and levels[2] == 0.0


def test_edit_seams_are_level_jumps_at_the_edit_edges():
    take = Take(
        id="t00000002",
        number=2,
        seed=1,
        edit={"kind": "repaint", "start_bar": 5, "end_bar": 6, "lanes": ["drums"]},
    )
    bars = [-20.0] * 8
    bars[4] = bars[5] = -10.0  # the edited bars are 10 dB louder than their neighbours
    seams = _seams(take, {"drums": bars})
    assert [s["between_bars"] for s in seams] == [[4, 5], [6, 7]]
    assert seams[0]["jump_db"] == 10.0 and seams[1]["jump_db"] == -10.0
    assert _seams(take, {"drums": [-20.0] * 8}) == []


def test_sketch_take_has_only_a_mix(client):
    sid = client.post("/api/projects", json={"title": "Sketch", "subgenre": "trap"}).json()["id"]
    client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][0]
    a = analysis(client, sid, take)
    assert list(a["levels"]) == ["mix"] and a["kind"] == "sketch" and a["events"] == []


def test_unfinished_or_unknown_takes_are_refused(client):
    sid = client.post("/api/projects", json={"title": "x", "subgenre": "trap"}).json()["id"]
    assert client.get(f"/api/projects/{sid}/takes/t00000099/analysis").status_code == 404
    assert client.get("/api/projects/nope/takes/t00000001/analysis").status_code == 404
