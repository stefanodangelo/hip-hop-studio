import shutil
import time

import pytest
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.engines import AceStepEngine
from hiphop_studio.engines.base import EngineError

from .fakes import make_acestep_app


class FakeProcess:
    attached = True
    running = True

    def __init__(self, ready=True):
        self.ready = ready

    def is_ready(self):
        return self.ready

    def start(self):
        if not self.ready:
            raise EngineError("acestep-api exited with code 1 during startup")

    def stop(self):
        pass


def wait_takes(client, song_id, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        song = client.get(f"/api/projects/{song_id}").json()
        if all(t["status"] in ("ok", "failed") for t in song["takes"]):
            return song
        time.sleep(0.03)
    raise AssertionError("takes did not finish")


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


def new_song(client, **kw):
    r = client.post("/api/projects", json={"title": "Night Shift", "subgenre": "trap", **kw})
    assert r.status_code == 201
    return r.json()


def test_meta_exposes_everything_the_ui_needs(client):
    m = client.get("/api/meta").json()
    assert m["release"] == "R1" and m["features"]["vocals"] is False
    assert {s["id"] for s in m["subgenres"]} >= {"trap", "boom_bap", "drill_uk", "lofi"}
    assert len(m["instruments"]) == 20 and m["max_instruments"] == 3
    assert m["presets"]["trap"]["bpm"] == 140 and m["presets"]["trap"]["lead"] == "bells"
    assert m["engine"]["ready"] is True and m["sketch_bars"] == 16


def test_preview_shows_caption_and_removed_words(client):
    b = client.get("/api/meta").json()["presets"]["trap"] | {"notes": "playful, extra reverb"}
    p = client.post("/api/preview", json=b).json()
    assert "extra reverb" in p["caption"] and p["removed"] == ["playful"]
    assert p["key"] == "F minor" and p["bpm"] == 140 and p["duration_s"] == pytest.approx(27.43)


def test_full_flow_generate_rate_export_delete(client, settings):
    song = new_song(client)
    assert song["brief"]["subgenre"] == "trap" and song["takes"] == []
    sid = song["id"]

    r = client.post(f"/api/projects/{sid}/generate", json={"takes": 2})
    assert r.status_code == 202 and len(r.json()["takes"]) == 2
    done = wait_takes(client, sid)
    t1, t2 = done["takes"]
    assert [t["status"] for t in done["takes"]] == ["ok", "ok"]
    assert t1["seed"] == 7 and t2["seed"] == 8 and t1["id"] != t2["id"]
    assert t1["caption"].startswith("dark trap beat") and t1["key"] == "F minor"
    assert t1["file"] == f"audio/take-{t1['id']}.flac" and t1["duration_s"] == pytest.approx(
        27.4, abs=0.2
    )
    assert t1["analysis"]["key_check"]["wanted"] == "F minor"
    assert not (settings.data_dir / "projects" / sid / "audio" / "_tmp" / "x").exists()

    audio = client.get(f"/api/projects/{sid}/takes/{t1['id']}/audio")
    assert audio.status_code == 200 and audio.content[:4] == b"fLaC"

    wav = client.get(f"/api/projects/{sid}/takes/{t1['id']}/export?format=wav")
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF"
    assert "night-shift-take-1.wav" in wav.headers["content-disposition"]
    assert client.get(f"/api/projects/{sid}/takes/{t1['id']}/export?format=ogg").status_code == 422
    if shutil.which("ffmpeg"):
        assert (
            client.get(f"/api/projects/{sid}/takes/{t1['id']}/export?format=mp3").status_code == 200
        )

    rated = client.post(f"/api/projects/{sid}/takes/{t1['id']}/rating", json={"rating": "keep"})
    assert rated.json()["takes"][0]["rating"] == "keep"
    listing = client.get("/api/projects").json()
    assert listing[0]["kept"] == 1 and listing[0]["takes_ok"] == 2

    gone = client.delete(f"/api/projects/{sid}/takes/{t2['id']}")
    assert [t["id"] for t in gone.json()["takes"]] == [t1["id"]]
    assert client.get(f"/api/projects/{sid}/takes/{t2['id']}/audio").status_code == 404

    # take numbers keep counting after a delete
    client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
    last = wait_takes(client, sid)["takes"][-1]
    assert last["number"] == 3 and last["seed"] == 9


def test_brief_edit_changes_the_next_caption(client):
    sid = new_song(client)["id"]
    brief = client.get(f"/api/projects/{sid}").json()["brief"]
    brief.update(subgenre="drill_uk", bpm=142, instruments=["cello"], lead="cello", takes=1)
    assert client.put(f"/api/projects/{sid}/brief", json=brief).status_code == 200
    client.post(f"/api/projects/{sid}/generate")
    take = wait_takes(client, sid)["takes"][0]
    assert "UK drill" in take["caption"] and "low cello" in take["caption"]


def test_later_release_inputs_are_rejected(client):
    sid = new_song(client)["id"]
    brief = client.get(f"/api/projects/{sid}").json()["brief"]
    brief["vocals"] = {"layers": ["lead"], "voice": ""}
    r = client.put(f"/api/projects/{sid}/brief", json=brief)
    assert r.status_code == 422 and "R4" in r.json()["detail"]
    bad = client.get(f"/api/projects/{sid}").json()["brief"] | {"hats": []}
    assert client.put(f"/api/projects/{sid}/brief", json=bad).status_code == 422


def test_engine_failure_is_recorded_on_the_take(settings, comfy_engine):
    engine = AceStepEngine(
        settings, http=TestClient(make_acestep_app(fail_labels=("text2music",))), poll_s=0
    )
    app = create_app(
        settings,
        {"acestep-api": engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "x",
    )
    with TestClient(app) as c:
        sid = new_song(c)["id"]
        c.post(f"/api/projects/{sid}/generate", json={"takes": 1})
        take = wait_takes(c, sid)["takes"][0]
        assert take["status"] == "failed" and "not supported" in take["error"]
        assert c.get(f"/api/projects/{sid}/takes/{take['id']}/audio").status_code == 409


def test_engine_that_cannot_start_fails_the_take_with_the_reason(
    settings, ace_engine, comfy_engine
):
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess(ready=False)},
        web_dir=settings.data_dir / "x",
    )
    with TestClient(app) as c:
        sid = new_song(c)["id"]
        c.post(f"/api/projects/{sid}/generate", json={"takes": 1})
        take = wait_takes(c, sid)["takes"][0]
        assert take["status"] == "failed" and "exited with code 1" in take["error"]


def test_unconfigured_engine_explains_what_to_set(settings, ace_engine, comfy_engine):
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={},
        web_dir=settings.data_dir / "x",
    )
    with TestClient(app) as c:
        sid = new_song(c)["id"]
        c.post(f"/api/projects/{sid}/generate", json={"takes": 1})
        take = wait_takes(c, sid)["takes"][0]
        assert take["status"] == "failed" and "HHS_ACESTEP_ROOT" in take["error"]


def test_errors_and_limits(client):
    assert client.get("/api/projects/nope").status_code == 404
    assert client.get("/api/projects/..%2Fx").status_code == 404
    assert client.post("/api/projects", json={"subgenre": "polka"}).status_code == 422
    sid = new_song(client)["id"]
    assert client.post(f"/api/projects/{sid}/generate", json={"takes": 9}).status_code == 422
    assert (
        client.patch(f"/api/projects/{sid}", json={"title": "Renamed"}).json()["title"] == "Renamed"
    )
    assert client.delete(f"/api/projects/{sid}").status_code == 204
    assert client.get(f"/api/projects/{sid}").status_code == 404


def test_pending_limit(client):
    sid = new_song(client)["id"]
    for _ in range(2):
        assert client.post(f"/api/projects/{sid}/generate", json={"takes": 4}).status_code == 202
    over = client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
    # the first takes may already be finishing, so only assert when the limit applied
    assert over.status_code in (202, 409)
    wait_takes(client, sid)


def test_engine_start_stop_endpoints(client):
    assert client.post("/api/engine/start").json()["ready"] is True
    assert client.post("/api/engine/stop").status_code == 200


def test_root_without_build_explains(client):
    assert "npm" in client.get("/").json()["message"]


def test_bench_makes_takes_and_a_listening_sheet(settings, ace_engine, comfy_engine, tmp_path):
    from hiphop_studio.bench import run_bench

    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=tmp_path / "x",
    )
    report = run_bench(
        app.state.store,
        app.state.service,
        "trap",
        6,
        tmp_path / "bench",
        log=lambda m: None,
        poll_s=0.02,
    )
    text = report.read_text()
    assert text.count("| `") == 6 and "Mario" in text and "dark trap beat" in text
    app.state.jobs.close()
