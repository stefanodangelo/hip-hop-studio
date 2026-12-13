"""Split vocals and mute: the instrumental comes out of the mix and the export."""

import dataclasses

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from .test_arrangement_api import wait_ok
from .test_minimax import make_ctx, new_draft_song, sung_arrangement
from .test_studio_api import read_take


def energy_at(path, freq):
    x, sr = sf.read(path, always_2d=True)
    spec = np.abs(np.fft.rfft(x[:, 0]))
    return float(spec[int(freq * len(x) / sr)])


def child_of(client, sid, parent_id, kind):
    takes = client.get(f"/api/projects/{sid}").json()["takes"]
    return next(t for t in takes if t["parent"] == parent_id and t["edit"]["kind"] == kind)


def test_muting_the_vocal_lanes_makes_the_mix_and_export_instrumental(minimax_settings):
    app, _, ace = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        jobs = len(ace.state.fake["submitted"])

        r = client.post(f"/api/projects/{sid}/takes/{base['id']}/vocals/split")
        assert r.status_code == 201, r.text
        quiet = child_of(client, sid, base["id"], "split_vocals")
        assert quiet["status"] == "ok" and sorted(quiet["muted"]) == ["adlibs", "lead"]
        assert (
            len(ace.state.fake["submitted"]) == jobs
        )  # the lanes were already apart: no engine job
        assert set(quiet["lanes"]) == set(base["lanes"])  # nothing was thrown away

        store = client.app.state.store
        song = store.load(sid)
        sung = client.app.state.studio.renderer.render_path(song, song.take(base["id"]))
        inst = client.app.state.studio.renderer.render_path(song, song.take(quiet["id"]))
        assert energy_at(inst, 2000) < 0.1 * energy_at(sung, 2000)  # the lead tone is gone
        assert energy_at(inst, 2600) < 0.1 * energy_at(sung, 2600)  # and so is the backing

        out = client.get(f"/api/projects/{sid}/takes/{quiet['id']}/export?format=wav")
        assert out.status_code == 200 and "instrumental" in out.headers["content-disposition"]
        loud = client.get(f"/api/projects/{sid}/takes/{base['id']}/export?format=wav")
        assert "instrumental" not in loud.headers["content-disposition"]
        zipped = client.get(f"/api/projects/{sid}/takes/{quiet['id']}/stems")
        assert zipped.status_code == 200 and b"lead" not in zipped.content[:4000]

        again = client.post(f"/api/projects/{sid}/takes/{quiet['id']}/vocals/split")
        assert again.status_code == 409  # already muted

        n_takes = len(client.get(f"/api/projects/{sid}").json()["takes"])
        back = client.put(f"/api/projects/{sid}/takes/{quiet['id']}/vocals/on", json={"on": True})
        assert back.status_code == 200, back.text
        takes = back.json()["takes"]
        assert len(takes) == n_takes  # a switch, not a new version
        assert next(t for t in takes if t["id"] == quiet["id"])["muted"] == []
        loud2 = client.get(f"/api/projects/{sid}/takes/{quiet['id']}/export?format=wav")
        assert "instrumental" not in loud2.headers["content-disposition"]


def test_the_vocals_switch_turns_vocals_off_and_on_in_place(minimax_settings):
    app, _, _ = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        url = f"/api/projects/{sid}/takes/{base['id']}/vocals/on"

        off = client.put(url, json={"on": False})
        assert off.status_code == 200, off.text
        [t] = [t for t in off.json()["takes"] if t["id"] == base["id"]]
        assert sorted(t["muted"]) == ["adlibs", "lead"]
        out = client.get(f"/api/projects/{sid}/takes/{base['id']}/export?format=wav")
        assert "instrumental" in out.headers["content-disposition"]

        on = client.put(url, json={"on": True})
        [t] = [t for t in on.json()["takes"] if t["id"] == base["id"]]
        assert t["muted"] == []


def test_an_edit_of_a_muted_version_stays_muted(minimax_settings):
    app, _, _ = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        client.post(f"/api/projects/{sid}/takes/{base['id']}/vocals/split")
        quiet = child_of(client, sid, base["id"], "split_vocals")
        r = client.post(
            f"/api/projects/{sid}/takes/{quiet['id']}/vocals/move",
            json={"from_lane": "adlibs", "to_lane": "vocalisms", "start_bar": 1, "end_bar": 2},
        )
        assert r.status_code == 201, r.text
        moved = child_of(client, sid, quiet["id"], "move")
        assert sorted(moved["muted"]) == ["adlibs", "lead"]


def fold_vocals_into_music(client, sid, take):
    """Make a take like an ACE-Step song whose singing sits inside the Music lane."""
    store = client.app.state.store
    paths = {k: store.resolve_file(sid, v) for k, v in take["lanes"].items()}
    parts = {k: sf.read(str(p), dtype="float32", always_2d=True) for k, p in paths.items()}
    sr = parts["music"][1]
    n = min(len(v[0]) for v in parts.values())
    folded = sum(parts[k][0][:n] for k in ("music", "lead", "adlibs"))
    sf.write(str(paths["music"]), folded.astype("float32") * 0.8, sr, format="FLAC")

    def drop(song):
        t = song.take(take["id"])
        t.lanes = {k: v for k, v in t.lanes.items() if k in ("drums", "music")}

    store.update(sid, drop)


def test_singing_inside_the_music_lane_is_pulled_out_then_muted(minimax_settings):
    app, _, ace = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        fold_vocals_into_music(client, sid, base)
        base = next(
            t for t in client.get(f"/api/projects/{sid}").json()["takes"] if t["id"] == base["id"]
        )
        assert set(base["lanes"]) == {"drums", "music"}
        r = client.post(f"/api/projects/{sid}/takes/{base['id']}/vocals/split")
        assert r.status_code == 201, r.text
        quiet = child_of(client, sid, base["id"], "split_vocals")
        assert quiet["status"] == "ok", quiet["error"]
        assert set(quiet["lanes"]) == {"drums", "music", "lead", "adlibs"}
        assert sorted(quiet["muted"]) == ["adlibs", "lead"]
        assert quiet["analysis"]["vocal_split"]["vocal_fit_pct"] >= 3
        lead, _ = read_take(client, sid, quiet, "lead")
        assert np.abs(lead).max() > 0.02
        song = client.app.state.store.load(sid)
        render = client.app.state.studio.renderer
        before = render.render_path(song, song.take(base["id"]))
        after = render.render_path(song, song.take(quiet["id"]))
        assert energy_at(after, 2000) < 0.3 * energy_at(before, 2000)


def test_a_beat_with_no_singing_is_not_split(settings):
    s = dataclasses.replace(settings, minimax_api_key="test-key")
    app, _, _ = make_ctx(s, vocals=False)
    with TestClient(app) as client:
        sid = new_draft_song(client)
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        r = client.post(f"/api/projects/{sid}/takes/{base['id']}/vocals/split")
        assert r.status_code == 409 and "no clear singing" in r.json()["detail"]


def test_peaks_outline_the_mix_and_each_lane(minimax_settings):
    app, _, _ = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        r = client.get(f"/api/projects/{sid}/takes/{base['id']}/peaks?n=200")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["n"] == 200 and len(body["mix"]) == 200
        assert set(body["lanes"]) == set(base["lanes"])
        assert all(len(v) == 200 and 0 <= min(v) and max(v) <= 1 for v in body["lanes"].values())
        assert max(body["lanes"]["lead"]) > 0.02
        again = client.get(f"/api/projects/{sid}/takes/{base['id']}/peaks?n=200").json()
        assert again == body  # cached, same answer
        assert client.get(f"/api/projects/{sid}/takes/nope/peaks").status_code in (404, 409)
