import io
import time
import zipfile

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.arrangement import template
from hiphop_studio.fx import Timeline

from .fakes import beat_audio
from .test_sketch_api import FakeProcess


def wait_ok(client, song_id, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        song = client.get(f"/api/projects/{song_id}").json()
        if all(t["status"] in ("ok", "failed") for t in song["takes"]):
            return song
        time.sleep(0.1)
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


def new_song(client):
    sid = client.post("/api/projects", json={"title": "Night Shift", "subgenre": "trap"}).json()[
        "id"
    ]
    return sid


def short_arrangement(events=()):
    a = template("loop_16").model_dump()
    a["events"] = list(events)
    return a


def test_meta_describes_arrangement(client):
    a = client.get("/api/meta").json()["arrangement"]
    kinds = {e["id"]: e for e in a["events"]}
    assert kinds["beat_stop"]["supported"] and not kinds["hat_roll"]["supported"]
    assert kinds["hat_roll"]["release"] == "R3" and kinds["beat_switch"]["release"] == "R6"
    assert {t["id"] for t in a["templates"]} == {"standard_64", "short_32", "loop_16"}
    assert [x["id"] for x in a["section_kinds"]] == ["intro", "verse", "hook", "bridge", "outro"]


def test_new_song_starts_with_the_standard_64_bar_arrangement(client):
    song = client.get(f"/api/projects/{new_song(client)}").json()
    assert (
        sum(s["bars"] for s in song["arrangement"]["sections"]) == 64
        and song["arrangement"]["events"] == []
    )


def test_arrangement_is_validated_and_saved(client):
    sid = new_song(client)
    ok = short_arrangement([{"type": "beat_stop", "bar": 5, "beat": 3, "length_beats": 2}])
    r = client.put(f"/api/projects/{sid}/arrangement", json=ok)
    assert r.status_code == 200 and r.json()["arrangement"]["events"][0]["bar"] == 5

    late = short_arrangement([{"type": "beat_stop", "bar": 16, "beat": 3, "length_beats": 8}])
    assert (
        "past the end" in client.put(f"/api/projects/{sid}/arrangement", json=late).json()["detail"]
    )
    later = short_arrangement([{"type": "hat_roll", "bar": 4}])
    assert "Studio" in client.put(f"/api/projects/{sid}/arrangement", json=later).json()["detail"]
    switch = short_arrangement([{"type": "beat_switch", "bar": 4}])
    assert "Studio" in client.put(f"/api/projects/{sid}/arrangement", json=switch).json()["detail"]
    bad = short_arrangement([{"type": "beat_stop", "bar": 4, "length_beats": 3}])
    assert client.put(f"/api/projects/{sid}/arrangement", json=bad).status_code == 422
    untagged = short_arrangement([{"type": "producer_tag", "bar": 4, "asset": "nope.wav"}])
    assert (
        "not been uploaded"
        in client.put(f"/api/projects/{sid}/arrangement", json=untagged).json()["detail"]
    )
    assert client.get(f"/api/projects/{sid}").json()["arrangement"]["events"][0]["bar"] == 5


def test_song_take_is_locked_split_and_rendered_with_events(client, settings):
    sid = new_song(client)
    events = [
        {"id": "aa000001", "type": "beat_stop", "bar": 9, "beat": 1, "length_beats": 4},
        {"id": "aa000002", "type": "drop_out", "bar": 13},
        {"id": "aa000003", "type": "filter", "bar": 1, "length_bars": 2, "direction": "in"},
    ]
    assert (
        client.put(f"/api/projects/{sid}/arrangement", json=short_arrangement(events)).status_code
        == 200
    )
    r = client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    assert r.status_code == 202 and r.json()["takes"][0]["kind"] == "song"

    song = wait_ok(client, sid)
    take = song["takes"][0]
    assert take["status"] == "ok", take["error"]
    assert take["kind"] == "song" and take["bars"] == 16
    assert take["structure"] == [{"kind": "verse", "bars": 16}]
    assert "[Verse - instrumental" in take["caption"] or take["caption"]
    grid = take["grid"]
    assert grid["locked"] and grid["est_bpm"] == pytest.approx(140 * 0.985, abs=0.3)
    assert take["split"]["method"] == "hpss" and take["split"]["leftover_pct"] < 1
    assert set(take["lanes"]) == {"drums", "music"}
    folder = settings.data_dir / "projects" / sid
    assert not list((folder / "audio").glob("*-raw*"))

    audio = client.get(f"/api/projects/{sid}/takes/{take['id']}/audio")
    assert audio.status_code == 200
    data, sr = sf.read(io.BytesIO(audio.content), always_2d=True)
    assert len(data) == round(16 * 240 / 140 * sr)  # exactly 16 bars
    tl = Timeline(len(data), 16, sr)
    stop = data[tl.bar_start(9) + 200 : tl.bar_start(10) - 200]
    assert np.abs(stop).max() < 1e-4  # the stop is silent on bar 9
    assert np.abs(data[tl.bar_start(10) + 2000 : tl.bar_start(11)]).max() > 0.01

    # the unrendered take on disk is not changed by the arrangement
    plain, _ = sf.read(folder / take["file"], always_2d=True)
    assert np.abs(plain[tl.bar_start(9) + 200 : tl.bar_start(10) - 200]).max() > 0.01

    # editing events re-renders without making anything new
    before = len(client.get(f"/api/projects/{sid}").json()["takes"])
    client.put(f"/api/projects/{sid}/arrangement", json=short_arrangement([]))
    again, _ = sf.read(
        io.BytesIO(client.get(f"/api/projects/{sid}/takes/{take['id']}/audio").content),
        always_2d=True,
    )
    assert np.abs(again[tl.bar_start(9) + 200 : tl.bar_start(10) - 200]).max() > 0.01
    assert len(client.get(f"/api/projects/{sid}").json()["takes"]) == before
    assert len(list((folder / "renders").glob(f"{take['id']}-*.flac"))) == 1  # stale render removed

    wav = client.get(f"/api/projects/{sid}/takes/{take['id']}/export?format=wav")
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF"

    z = zipfile.ZipFile(
        io.BytesIO(client.get(f"/api/projects/{sid}/takes/{take['id']}/stems").content)
    )
    names = z.namelist()
    assert any(n.endswith("-mix.wav") for n in names) and "song.json" in names
    assert sum(n.startswith("stems/") for n in names) == 2
    frames = {sf.info(io.BytesIO(z.read(n))).frames for n in names if n.endswith(".wav")}
    assert frames == {len(data)}

    gone = client.delete(f"/api/projects/{sid}/takes/{take['id']}")
    assert gone.status_code == 200
    assert not list((folder / "audio").glob(f"take-{take['id']}*"))
    assert not list((folder / "renders").glob(f"{take['id']}-*"))


def test_song_prompt_carries_section_tags_and_exact_length(client, ace_app):
    sid = new_song(client)
    a = template("short_32").model_dump()
    client.put(f"/api/projects/{sid}/arrangement", json=a)
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    wait_ok(client, sid)
    sent = ace_app.state.fake["submitted"][-1]
    # asked for 32 bars plus one spare bar, which grid lock trims off
    assert float(sent["audio_duration"]) == pytest.approx(33 * 240 / 140, abs=0.02)
    lyrics = sent["lyrics"]
    assert (
        lyrics.index("[Intro")
        < lyrics.index("[Verse")
        < lyrics.index("[Chorus")
        < lyrics.index("[Outro")
    )
    assert lyrics.count("[Verse") == 2 and "clear song structure" in sent["prompt"]


def test_song_generation_needs_a_valid_arrangement(client):
    sid = new_song(client)
    client.put(f"/api/projects/{sid}/arrangement", json={"sections": [], "events": []})
    r = client.post(f"/api/projects/{sid}/generate-song")
    assert r.status_code == 409 and "section" in r.json()["detail"]


def test_sketch_takes_are_unchanged_and_have_no_stems(client):
    sid = new_song(client)
    client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][0]
    assert take["kind"] == "sketch" and take["lanes"] is None
    assert client.get(f"/api/projects/{sid}/takes/{take['id']}/stems").status_code == 409


def test_producer_tag_upload_and_render(client):
    sid = new_song(client)
    tag = io.BytesIO()
    sf.write(tag, np.full((22050, 1), 0.4, dtype="float32"), 22050, format="WAV")
    up = client.post(f"/api/projects/{sid}/assets", files={"file": ("My Tag!.wav", tag.getvalue())})
    assert up.status_code == 201 and up.json()["name"] == "My_Tag_.wav"
    assert client.get(f"/api/projects/{sid}/assets").json()[0]["duration_s"] == 1.0
    assert (
        client.post(f"/api/projects/{sid}/assets", files={"file": ("x.txt", b"hello")}).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/projects/{sid}/assets", files={"file": ("x.wav", b"not audio")}
        ).status_code
        == 409
    )

    events = [{"type": "producer_tag", "bar": 5, "asset": "My_Tag_.wav", "gain_db": 0}]
    assert (
        client.put(f"/api/projects/{sid}/arrangement", json=short_arrangement(events)).status_code
        == 200
    )
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][0]
    with_tag, _ = sf.read(
        io.BytesIO(client.get(f"/api/projects/{sid}/takes/{take['id']}/audio").content),
        always_2d=True,
    )
    client.put(f"/api/projects/{sid}/arrangement", json=short_arrangement([]))
    without, sr = sf.read(
        io.BytesIO(client.get(f"/api/projects/{sid}/takes/{take['id']}/audio").content),
        always_2d=True,
    )
    s = Timeline(len(without), 16, sr).bar_start(5)
    # before the tag both renders are the same audio up to the loudness gain
    a, b = with_tag[: s - 1000, 0], without[: s - 1000, 0]
    gain = float(a @ b / (b @ b))
    assert np.abs(a - gain * b).max() < 1e-3
    # at its bar the tag adds a steady offset the plain render does not have
    seg = slice(s + sr // 10, s + sr // 2)
    assert abs(with_tag[seg, 0].mean() - gain * without[seg, 0].mean()) > 0.05


def test_arrangement_edits_are_not_lost_when_a_take_finishes(client):
    sid = new_song(client)
    client.put(f"/api/projects/{sid}/arrangement", json=short_arrangement())
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    ev = [{"type": "beat_stop", "bar": 3}]
    client.put(f"/api/projects/{sid}/arrangement", json=short_arrangement(ev))  # while processing
    song = wait_ok(client, sid)
    assert song["arrangement"]["events"][0]["bar"] == 3 and song["takes"][0]["status"] == "ok"


def test_beat_audio_helper_is_a_real_beat():
    data, sr = sf.read(io.BytesIO(beat_audio(10.0, 140)), always_2d=True)
    assert len(data) == 10 * sr and np.abs(data).max() > 0.2
