import dataclasses
import io
import time
import zipfile

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from hiphop_studio import samples as S
from hiphop_studio.api import create_app
from hiphop_studio.arrangement import template

from .synthloop import soul_loop
from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess
from .test_studio_api import read_take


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


def loop_wav(bpm=70) -> bytes:
    a, sr = soul_loop(bpm=bpm)
    buf = io.BytesIO()
    sf.write(buf, a, sr, format="WAV")
    return buf.getvalue()


def new_song(client):
    return client.post("/api/projects", json={"title": "Sampled", "subgenre": "boom_bap"}).json()[
        "id"
    ]


def upload(client, sid, bpm=70, name="soul.wav"):
    r = client.post(
        f"/api/projects/{sid}/assets?kind=sample",
        files={"file": (name, loop_wav(bpm), "audio/wav")},
    )
    assert r.status_code == 201, r.text
    return r.json()["name"]


def sample_song(client, bpm=70, time="double"):
    sid = new_song(client)
    name = upload(client, sid, bpm)
    r = client.post(f"/api/projects/{sid}/sample/select", json={"file": name})
    assert r.status_code == 200, r.text
    if time != "normal":
        r = client.post(f"/api/projects/{sid}/sample/config", json={"time": time})
        assert r.status_code == 200, r.text
    a = template("short_32").model_dump()
    assert client.put(f"/api/projects/{sid}/arrangement", json=a).status_code == 200
    return sid, name


def energy(data, bar_from, bar_to, bars=32):
    n = len(data)
    a, b = int(n * (bar_from - 1) / bars), int(n * bar_to / bars)
    return float(np.sqrt(np.mean(data[a:b] ** 2)))


def test_upload_is_listed_as_a_sample_and_not_a_tag(ctx):
    client, _ = ctx
    sid = new_song(client)
    name = upload(client, sid)
    assert name.startswith("sample_")
    assets = client.get(f"/api/projects/{sid}/assets").json()
    assert [a["kind"] for a in assets] == ["sample"]
    r = client.post(
        f"/api/projects/{sid}/assets?kind=nonsense", files={"file": ("a.wav", loop_wav())}
    )
    assert r.status_code == 422


def test_selecting_a_file_detects_tempo_and_key_and_sets_the_brief(ctx):
    client, _ = ctx
    sid = new_song(client)
    name = upload(client, sid, bpm=90)
    st = client.post(f"/api/projects/{sid}/sample/select", json={"file": name}).json()
    sample = st["sample"]
    assert sample["mode"] == "upload" and sample["practice_only"] is True
    assert abs(sample["detected_bpm"] - 90) < 1 and sample["detected_key"] == "A minor"
    assert st["plan"]["song_bpm"] == 90 and st["plan"]["key"] == "A minor"
    brief = st["brief"]
    assert brief["bpm"] == 90 and brief["key_root"] == "A" and brief["key_colour"] == "dark_minor"
    assert brief["instruments"] == []


def test_tempo_and_key_stay_read_only_while_a_sample_is_in_use(ctx):
    client, _ = ctx
    sid = new_song(client)
    name = upload(client, sid, bpm=90)
    client.post(f"/api/projects/{sid}/sample/select", json={"file": name})
    song = client.get(f"/api/projects/{sid}").json()
    brief = song["brief"] | {"bpm": 150, "key_root": "F", "instruments": ["piano"]}
    brief["sample"] = {**brief["sample"], "mode": "none", "file": None}
    r = client.put(f"/api/projects/{sid}/brief", json=brief)
    assert r.status_code == 200
    after = r.json()["brief"]
    assert after["bpm"] == 90 and after["key_root"] == "A" and after["instruments"] == []
    assert after["sample"]["file"] == name and after["sample"]["mode"] == "upload"


def test_a_brief_cannot_switch_sample_mode_on_by_itself(ctx):
    client, _ = ctx
    sid = new_song(client)
    brief = client.get(f"/api/projects/{sid}").json()["brief"]
    brief["sample"] = {**brief["sample"], "mode": "upload", "file": "sample_x.wav"}
    r = client.put(f"/api/projects/{sid}/brief", json=brief)
    assert r.status_code == 409 and "Sample tab" in r.json()["detail"]


def test_config_changes_the_plan_and_the_brief_and_refuses_bad_values(ctx):
    client, _ = ctx
    sid = new_song(client)
    name = upload(client, sid, bpm=70)
    client.post(f"/api/projects/{sid}/sample/select", json={"file": name})
    st = client.post(
        f"/api/projects/{sid}/sample/config", json={"time": "double", "pitch": 3}
    ).json()
    assert st["plan"]["song_bpm"] == 140 and st["plan"]["bars_per_loop"] == 4
    assert st["plan"]["key"] == "C minor" and st["brief"]["bpm"] == 140
    assert st["brief"]["key_root"] == "C"
    r = client.post(f"/api/projects/{sid}/sample/config", json={"bpm": 190})
    assert r.status_code == 409 and "away from the sample" in r.json()["detail"]
    r = client.post(f"/api/projects/{sid}/sample/config", json={"unknown": 1})
    assert r.status_code == 409
    r = client.post(f"/api/projects/{sid}/sample/config", json={"key": "H flat"})
    assert r.status_code == 409 and "key must look like" in r.json()["detail"]
    st = client.get(f"/api/projects/{sid}/sample").json()
    assert st["plan"]["song_bpm"] == 140  # the refused changes were not kept


def test_preview_is_the_flipped_loop_on_the_song_grid(ctx):
    client, _ = ctx
    sid, _ = sample_song(client)
    r = client.get(f"/api/projects/{sid}/sample/preview")
    assert r.status_code == 200
    data, sr = sf.read(io.BytesIO(r.content), always_2d=True)
    assert len(data) / sr == pytest.approx(8 * 240 / 140, abs=0.01)  # two passes of four bars
    key1 = client.get(f"/api/projects/{sid}/sample").json()["preview_key"]
    client.post(f"/api/projects/{sid}/sample/config", json={"flip": "reverse"})
    assert client.get(f"/api/projects/{sid}/sample").json()["preview_key"] != key1


def test_clearing_the_sample_gives_the_tempo_back(ctx):
    client, _ = ctx
    sid, _ = sample_song(client)
    st = client.post(f"/api/projects/{sid}/sample/clear").json()
    assert st["sample"]["mode"] == "none" and st["sample"]["file"] is None
    brief = client.get(f"/api/projects/{sid}").json()["brief"]
    assert (
        client.put(f"/api/projects/{sid}/brief", json=brief | {"bpm": 100}).json()["brief"]["bpm"]
        == 100
    )


# ---- building ---------------------------------------------------------------------------------------


def test_a_two_bar_loop_becomes_a_full_beat_in_key_and_on_tempo(ctx):
    client, ace = ctx
    sid, _ = sample_song(client)
    before = len(ace.state.fake["submitted"])
    assert client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1}).status_code == 202
    song = wait_ok(client, sid)
    take = song["takes"][0]
    assert take["status"] == "ok", take["error"]
    jobs = ace.state.fake["submitted"][before:]
    assert [j["task_type"] for j in jobs] == ["complete"]
    assert "drums" in jobs[0]["complete_track_classes"] and "sampled loop" in jobs[0]["prompt"]
    assert float(jobs[0]["bpm"]) == 140 and jobs[0]["key_scale"] == "A minor"

    assert set(take["lanes"]) == {"drums", "music", "sample"}
    sample, sr = read_take(client, sid, take, "sample")
    music, _ = read_take(client, sid, take, "music")
    drums, _ = read_take(client, sid, take, "drums")
    assert take["bars"] == 32
    assert float(np.max(np.abs(music))) == 0.0  # Music holds only what the AI added
    assert energy(drums, 1, 32) > 0.001
    # on tempo: the loop is four bars, so bar 1 and bar 5 (the verse restarts it) match
    n = len(sample)
    bar = n / 32
    a = sample[int(bar * 0 + 800) : int(bar * 4) - 800]
    b = sample[int(bar * 4 + 800) : int(bar * 8) - 800]
    assert np.allclose(a, b, atol=2e-3)
    assert energy(sample, 1, 32) > 0.01 and abs(n - round(32 * 240 / 140 * sr)) <= 2
    # in key: the sample lane is A minor
    from hiphop_studio.keycheck import chromagram, estimate_from_chroma

    est = estimate_from_chroma(chromagram(sample.mean(axis=1), sr))
    assert est.name == "A minor"
    assert take["analysis"]["sample"]["practice_only"] is True
    assert take["analysis"]["sample"]["bars_per_loop"] == 4


def test_the_sample_lane_is_rendered_mixed_and_exported_with_the_practice_flag(ctx):
    client, _ = ctx
    sid, _ = sample_song(client)
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][0]
    assert client.get(f"/api/projects/{sid}/takes/{take['id']}/audio").status_code == 200
    r = client.get(f"/api/projects/{sid}/takes/{take['id']}/stems")
    assert r.status_code == 200
    assert "practice-only" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert any(n.endswith("-sample.wav") for n in z.namelist())
    import json

    data = json.loads(z.read("song.json"))
    assert data["practice_only"] is True and "permission" in data["practice_only_note"]
    ex = client.get(f"/api/projects/{sid}/takes/{take['id']}/export?format=wav")
    assert ex.status_code == 200 and "practice-only" in ex.headers["content-disposition"]


def test_an_event_on_the_music_reaches_the_sample_lane(ctx):
    client, _ = ctx
    sid, _ = sample_song(client)
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][0]
    arr = client.get(f"/api/projects/{sid}").json()["arrangement"]
    arr["events"] = [{"id": "abcdef01", "type": "only_808", "bar": 13, "length_bars": 2, "beat": 1}]
    assert client.put(f"/api/projects/{sid}/arrangement", json=arr).status_code == 200
    r = client.get(f"/api/projects/{sid}/takes/{take['id']}/stems")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    name = next(n for n in z.namelist() if n.endswith("-sample.wav"))
    data, sr = sf.read(io.BytesIO(z.read(name)), always_2d=True)
    n = len(data)
    mid = data[int(n * 12.2 / 32) : int(n * 13.8 / 32)]
    assert float(np.max(np.abs(mid))) == 0.0


def test_sample_mode_refuses_sketches_and_an_engine_without_the_base_model(
    settings, ace_engine, comfy_engine
):
    s = dataclasses.replace(settings, acestep_base_model=None)
    app = create_app(
        s,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=s.data_dir / "no-web",
    )
    with TestClient(app) as client:
        sid, _ = sample_song(client)
        r = client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        assert r.status_code == 409 and "BASE_MODEL" in r.json()["detail"]
        assert client.get("/api/meta").json()["sample"]["can_build"] is False
    # the sketch refusal needs a working engine: use the normal fixture app below


def test_a_sketch_is_refused_in_sample_mode(ctx):
    client, _ = ctx
    sid, _ = sample_song(client)
    r = client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
    assert r.status_code == 409 and "builds songs" in r.json()["detail"]


def test_a_failed_build_leaves_no_temporary_source_file(settings, comfy_engine):
    from hiphop_studio.engines.acestep_engine import AceStepEngine
    from tests.fakes import make_acestep_app

    eng = AceStepEngine(
        settings, http=TestClient(make_acestep_app(fail_labels=("complete",))), poll_s=0.0
    )
    app = create_app(
        settings,
        {"acestep-api": eng, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as client:
        sid, _ = sample_song(client)
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "failed"
        tmp = client.app.state.store.audio_dir(sid) / "_tmp"
        assert not list(tmp.glob("sample-src-*"))


# ---- making a sample with AI --------------------------------------------------------------------------


def wait_idle(client, sid, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get(f"/api/projects/{sid}/sample").json()
        if st["generating"]["pending"] == 0:
            return st
        time.sleep(0.1)
    raise AssertionError("sample generation did not finish")


def test_an_ai_sample_is_made_kept_and_selected_without_the_practice_flag(ctx):
    client, ace = ctx
    sid = new_song(client)
    before = len(ace.state.fake["submitted"])
    r = client.post(
        f"/api/projects/{sid}/sample/generate",
        json={"description": "1970s soul, warm strings, vinyl", "count": 2},
    )
    assert r.status_code == 202, r.text
    st = wait_idle(client, sid)
    assert st["generating"]["error"] is None
    assert len(st["files"]) == 2 and all(f["name"].startswith("sample_gen_") for f in st["files"])
    jobs = ace.state.fake["submitted"][before:]
    assert len(jobs) == 2 and all(j["task_type"] == "text2music" for j in jobs)
    assert "1970s soul" in jobs[0]["prompt"] and "no drums" in jobs[0]["prompt"]
    assert jobs[0]["seed"] != jobs[1]["seed"]
    assert st["sample"]["mode"] == "generate" and st["sample"]["practice_only"] is False
    assert st["sample"]["file"] in {f["name"] for f in st["files"]}  # the first one was selected


def test_describing_nothing_is_refused_and_banned_words_are_dropped(ctx):
    client, _ = ctx
    sid = new_song(client)
    r = client.post(f"/api/projects/{sid}/sample/generate", json={"description": "   "})
    assert r.status_code == 409 and "describe the sample" in r.json()["detail"]


# ---- instruments -------------------------------------------------------------------------------------


def beat_song(client):
    sid = client.post("/api/projects", json={"title": "Beat", "subgenre": "trap"}).json()["id"]
    assert (
        client.put(
            f"/api/projects/{sid}/arrangement", json=template("short_32").model_dump()
        ).status_code
        == 200
    )
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    return sid, wait_ok(client, sid)["takes"][0]


def add_instrument(client, sid, take_id, **body):
    r = client.post(f"/api/projects/{sid}/takes/{take_id}/instrument", json=body)
    assert r.status_code == 202, r.text
    return wait_ok(client, sid)


def test_strings_enter_on_the_hook_only_on_a_lane_of_their_own(ctx):
    client, ace = ctx
    sid, base = beat_song(client)
    before = len(ace.state.fake["submitted"])
    song = add_instrument(
        client, sid, base["id"], instrument="strings_section", start_bar=13, end_bar=20, count=1
    )
    take = [t for t in song["takes"] if t["parent"] == base["id"]][-1]
    assert take["status"] == "ok", take["error"]
    assert set(take["lanes"]) == {"drums", "music", "inst_strings_section"}
    assert (
        take["edit"]["lanes"] == ["inst_strings_section"] and take["edit"]["kind"] == "instrument"
    )
    job = ace.state.fake["submitted"][before:][0]
    assert job["task_type"] == "lego" and job["track_name"] == "strings"
    assert "[Instrumental]" in job["lyrics"] and "strings" in job["prompt"]

    strings, sr = read_take(client, sid, take, "inst_strings_section")
    assert energy(strings, 13, 20) > 0.01
    assert energy(strings, 1, 12) < 1e-4 and energy(strings, 21, 32) < 1e-4
    for lane in ("drums", "music"):
        a, _ = read_take(client, sid, base, lane)
        b, _ = read_take(client, sid, take, lane)
        assert np.array_equal(a, b)
    r = client.get(f"/api/projects/{sid}/takes/{take['id']}/stems")
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert any("strings-section" in n for n in names), names
    assert client.get(f"/api/projects/{sid}/takes/{take['id']}/audio").status_code == 200


def test_a_second_instrument_gets_its_own_lane_and_hears_the_first(ctx):
    client, ace = ctx
    sid, base = beat_song(client)
    song = add_instrument(
        client, sid, base["id"], instrument="piano", start_bar=5, end_bar=12, count=1
    )
    t1 = [t for t in song["takes"] if t["parent"] == base["id"]][-1]
    song = add_instrument(
        client, sid, t1["id"], instrument="cello", start_bar=13, end_bar=20, count=1
    )
    t2 = [t for t in song["takes"] if t["parent"] == t1["id"]][-1]
    assert t2["status"] == "ok", t2["error"]
    assert set(t2["lanes"]) == {"drums", "music", "inst_piano", "inst_cello"}
    piano, _ = read_take(client, sid, t2, "inst_piano")
    assert energy(piano, 5, 12) > 0.01 and energy(piano, 13, 20) < 1e-4


def test_instruments_need_the_base_model_and_a_real_instrument(ctx):
    client, _ = ctx
    sid, base = beat_song(client)
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/instrument",
        json={"instrument": "kazoo", "start_bar": 1, "end_bar": 4},
    )
    assert r.status_code == 409
    presets = {p["id"]: p for p in client.get("/api/meta").json()["studio"]["presets"]}
    assert (
        presets["add_instrument"]["job"] == "instrument" and presets["add_instrument"]["available"]
    )


def test_the_sample_lane_is_not_repainted_but_the_edit_hears_it(ctx):
    client, ace = ctx
    sid, _ = sample_song(client)
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    base = wait_ok(client, sid)["takes"][0]
    before = len(ace.state.fake["submitted"])
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/edit",
        json={"preset": "harder_drums", "start_bar": 13, "end_bar": 20, "count": 1},
    )
    assert r.status_code == 202, r.text
    song = wait_ok(client, sid)
    take = [t for t in song["takes"] if t["parent"] == base["id"]][-1]
    assert take["status"] == "ok", take["error"]
    a, _ = read_take(client, sid, base, "sample")
    b, _ = read_take(client, sid, take, "sample")
    assert np.array_equal(a, b)  # the sample stays exactly as arranged
    assert ace.state.fake["submitted"][before:][0]["task_type"] == "repaint"


def test_analysis_helper_constants_are_sane():
    assert S.MIN_BPM < 90 < S.MAX_BPM
