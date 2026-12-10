import io
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.arrangement import template
from hiphop_studio.banned import find_banned
from hiphop_studio.fx import Timeline
from hiphop_studio.phrases import SUBGENRE_LABELS
from hiphop_studio.studio import PRESETS

from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess


@pytest.fixture
def ctx(settings, ace_engine, comfy_engine, ace_app):
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as c:
        yield c, ace_app, settings


def song_with_take(client):
    sid = client.post("/api/projects", json={"title": "Night Shift", "subgenre": "trap"}).json()[
        "id"
    ]
    a = template("short_32").model_dump()  # intro 4, verse 8, hook 8, verse 8, outro 4
    assert client.put(f"/api/projects/{sid}/arrangement", json=a).status_code == 200
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    song = wait_ok(client, sid)
    return sid, song["takes"][0]


def read_take(client, sid, take, lane):
    path = client.app.state.store.resolve_file(sid, take["lanes"][lane])
    data, sr = sf.read(path, always_2d=True)
    return data, sr


def edit(client, sid, take_id, **body):
    r = client.post(f"/api/projects/{sid}/takes/{take_id}/edit", json=body)
    return r


def test_meta_lists_the_studio_presets(ctx):
    client, _, _ = ctx
    m = client.get("/api/meta").json()["studio"]
    ids = {p["id"]: p for p in m["presets"]}
    assert ids["harder_drums"]["available"] and ids["harder_drums"]["lanes"] == ["drums"]
    assert not ids["new_melody"]["available"] and "base model" in ids["new_melody"]["why"]
    assert m["max_region_bars"] == 16 and m["context_bars"] == 1


@pytest.mark.parametrize("subgenre", sorted(SUBGENRE_LABELS))
def test_preset_phrases_pass_the_banned_word_filter(subgenre):
    for p in PRESETS:
        assert find_banned(p.phrase, subgenre) == [], (p.id, subgenre)


def test_repaint_replaces_only_the_selected_bars_and_lane(ctx):
    client, app, settings = ctx
    sid, base = song_with_take(client)
    drums0, sr = read_take(client, sid, base, "drums")
    music0, _ = read_take(client, sid, base, "music")
    r = edit(client, sid, base["id"], preset="harder_drums", start_bar=9, end_bar=16, count=1)
    assert r.status_code == 202
    song = wait_ok(client, sid)
    take = next(t for t in song["takes"] if t["parent"] == base["id"])
    assert take["status"] == "ok", take["error"]
    assert take["kind"] == "song" and take["bars"] == 32 and take["number"] == 2
    assert take["edit"]["preset"] == "harder_drums" and take["edit"]["lanes"] == ["drums"]
    assert (take["edit"]["start_bar"], take["edit"]["end_bar"]) == (9, 16)
    assert "punchier kick" in take["edit"]["prompt"]

    drums1, _ = read_take(client, sid, take, "drums")
    music1, _ = read_take(client, sid, take, "music")
    n = len(drums0)
    assert len(drums1) == n and len(music1) == n  # the length never changes
    tl = Timeline(n, 32, sr)
    s, e = tl.bar_start(9), tl.bar_start(17)
    half = int(sr * 0.024 / 2) + 4
    # outside the region and its crossfades the drums are the parent's, sample for sample
    assert np.array_equal(drums1[: s - half], drums0[: s - half])
    assert np.array_equal(drums1[e + half :], drums0[e + half :])
    assert not np.allclose(drums1[s + half : e - half], drums0[s + half : e - half], atol=1e-3)
    # the other lane is untouched everywhere
    assert np.array_equal(music1, music0)

    # the seam: no sample-to-sample jump bigger than the material itself has
    mix1 = drums1 + music1
    mix0 = drums0 + music0
    for edge in (s, e):
        seg = np.abs(np.diff(mix1[edge - 400 : edge + 400, 0])).max()
        assert seg <= max(np.abs(np.diff(mix0[:, 0])).max() * 1.5, 0.35)

    # the engine got the region plus one bar each side, not the whole song
    sent = [f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"][-1]
    bar = 240 / 140
    assert float(sent["repainting_start"]) == pytest.approx(bar, abs=0.01)
    assert float(sent["repainting_end"]) == pytest.approx(9 * bar, abs=0.01)


def test_switching_between_versions_needs_no_render(ctx):
    client, _, settings = ctx
    sid, base = song_with_take(client)
    edit(client, sid, base["id"], preset="harder_drums", start_bar=5, end_bar=8, count=1)
    take = next(t for t in wait_ok(client, sid)["takes"] if t["parent"])
    folder = settings.data_dir / "projects" / sid / "renders"
    assert list(folder.glob(f"{take['id']}-*.flac")), "edit takes are rendered when they finish"
    t0 = time.time()
    r = client.get(f"/api/projects/{sid}/takes/{take['id']}/audio")
    assert r.status_code == 200 and time.time() - t0 < 1.0


def test_count_makes_several_candidates_with_different_seeds(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    edit(
        client,
        sid,
        base["id"],
        preset="free_text",
        prompt="darker 808, more space",
        start_bar=13,
        end_bar=20,
        lanes=["drums", "music"],
        count=3,
    )
    takes = [t for t in wait_ok(client, sid)["takes"] if t["parent"] == base["id"]]
    assert len(takes) == 3 and all(t["status"] == "ok" for t in takes), [t["error"] for t in takes]
    assert len({t["seed"] for t in takes}) == 3
    assert takes[0]["edit"]["prompt"] == "darker 808, more space"


def test_presets_resolve_their_own_bars(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    edit(client, sid, base["id"], preset="hat_rolls", start_bar=9, end_bar=16, count=1)
    edit(client, sid, base["id"], preset="fill_into_hook", start_bar=13, end_bar=20, count=1)
    # beat switch from bar 14 runs to the end of its section, which is bar 20 (hook, bars 13-20)
    edit(client, sid, base["id"], preset="beat_switch", start_bar=14, end_bar=14, count=1)
    takes = [t for t in wait_ok(client, sid)["takes"] if t["parent"]]
    got = {t["edit"]["preset"]: (t["edit"]["start_bar"], t["edit"]["end_bar"]) for t in takes}
    assert got == {"hat_rolls": (16, 16), "fill_into_hook": (12, 12), "beat_switch": (14, 20)}


def test_bad_edits_are_refused_with_a_reason(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    t = base["id"]
    assert (
        "describe what"
        in edit(client, sid, t, preset="free_text", start_bar=1, end_bar=4).json()["detail"]
    )
    assert (
        "no bar before"
        in edit(client, sid, t, preset="fill_into_hook", start_bar=1, end_bar=4).json()["detail"]
    )
    assert (
        "song has 32"
        in edit(client, sid, t, preset="harder_drums", start_bar=30, end_bar=40).json()["detail"]
    )
    assert (
        "at most 16"
        in edit(client, sid, t, preset="harder_drums", start_bar=1, end_bar=20).json()["detail"]
    )
    assert (
        "base model"
        in edit(client, sid, t, preset="new_melody", start_bar=1, end_bar=4).json()["detail"]
    )
    assert (
        "not a repaint"
        in edit(client, sid, t, preset="copy_section", start_bar=1, end_bar=4).json()["detail"]
    )
    assert (
        "Drums + 808, Music"
        in edit(
            client, sid, t, preset="harder_drums", start_bar=1, end_bar=4, lanes=["bass"]
        ).json()["detail"]
    )
    assert (
        edit(client, sid, "nope", preset="harder_drums", start_bar=1, end_bar=4).status_code == 404
    )
    assert client.get(f"/api/projects/{sid}").json()["takes"][-1]["id"] == t  # nothing was queued


def test_banned_words_are_removed_from_the_description(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    edit(
        client,
        sid,
        base["id"],
        preset="free_text",
        prompt="playful music box melody",
        start_bar=5,
        end_bar=8,
        count=1,
    )
    take = next(t for t in wait_ok(client, sid)["takes"] if t["parent"])
    assert "playful" in take["edit"]["removed"] and "playful" not in take["edit"]["prompt"]


def test_only_finished_song_takes_can_be_edited(ctx):
    client, _, _ = ctx
    sid = client.post("/api/projects", json={"title": "x", "subgenre": "trap"}).json()["id"]
    client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
    sketch = wait_ok(client, sid)["takes"][0]
    r = edit(client, sid, sketch["id"], preset="harder_drums", start_bar=1, end_bar=4)
    assert r.status_code == 409 and "finished song take" in r.json()["detail"]


def test_copy_from_another_section_is_an_exact_audio_copy(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    music0, sr = read_take(client, sid, base, "music")
    drums0, _ = read_take(client, sid, base, "drums")
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/copy",
        json={"source_start": 5, "target_start": 21, "bars": 8},
    )
    assert r.status_code == 201
    take = next(t for t in r.json()["takes"] if t["parent"])
    assert take["status"] == "ok" and take["edit"]["kind"] == "copy"
    music1, _ = read_take(client, sid, take, "music")
    tl = Timeline(len(music0), 32, sr)
    half = int(sr * 0.024 / 2) + 4
    s, e = tl.bar_start(21), tl.bar_start(29)
    src = music0[tl.bar_start(5) : tl.bar_start(5) + (e - s)]
    assert np.array_equal(music1[s + half : e - half], src[half : e - s - half])
    assert np.array_equal(music1[: s - half], music0[: s - half])
    # the same bars again would overlap
    bad = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/copy",
        json={"source_start": 5, "target_start": 9, "bars": 8},
    )
    assert bad.status_code == 409 and "overlap" in bad.json()["detail"]


def test_history_survives_deleting_a_take_in_the_middle(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    edit(client, sid, base["id"], preset="harder_drums", start_bar=5, end_bar=8, count=1)
    a = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == base["id"])
    edit(client, sid, a["id"], preset="hat_rolls", start_bar=9, end_bar=12, count=1)
    b = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == a["id"])
    assert client.delete(f"/api/projects/{sid}/takes/{a['id']}").status_code == 200
    takes = {t["id"]: t for t in client.get(f"/api/projects/{sid}").json()["takes"]}
    assert takes[b["id"]]["parent"] == base["id"]


def test_edits_of_edits_and_stems_export(ctx):
    client, _, _ = ctx
    sid, base = song_with_take(client)
    edit(client, sid, base["id"], preset="harder_drums", start_bar=5, end_bar=8, count=1)
    a = next(t for t in wait_ok(client, sid)["takes"] if t["parent"])
    edit(client, sid, a["id"], preset="hat_rolls", start_bar=9, end_bar=12, count=1)
    wait_ok(client, sid)
    z = client.get(f"/api/projects/{sid}/takes/{a['id']}/stems")
    assert z.status_code == 200 and z.content[:2] == b"PK"
    wav = client.get(f"/api/projects/{sid}/takes/{a['id']}/export?format=wav")
    data, sr = sf.read(io.BytesIO(wav.content), always_2d=True)
    assert len(data) == round(32 * 240 / 140 * sr) or abs(len(data) - 32 * 240 / 140 * sr) < 2
