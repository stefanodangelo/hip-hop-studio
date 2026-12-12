import dataclasses
import io

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.arrangement import Arrangement, template
from hiphop_studio.banned import find_banned
from hiphop_studio.phrases import (
    ADLIB_DELIVERY,
    ADLIB_DENSITY,
    LEAD_DELIVERY,
    SUBGENRE_LABELS,
    VOCALISM_DELIVERY,
    VOCALISM_KIND,
    VOICE_PRESETS,
)
from hiphop_studio.projects import ProjectError
from hiphop_studio.regions import Region
from hiphop_studio.vocals import plan_steps, ready
from tests.fakes import make_acestep_app

from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess
from .test_studio_api import read_take


def build(settings, ace_engine, comfy_engine, ace_app=None):
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    return TestClient(app)


@pytest.fixture
def ctx(settings, ace_engine, comfy_engine, ace_app):
    with build(settings, ace_engine, comfy_engine) as c:
        yield c, ace_app


def plan(arr: dict, lead=(1, 2, 3), adlibs=(2, 3), oohs=(3,), same=None) -> dict:
    """short_32: intro 4, verse 8, hook 8, verse 8, outro 4. Section 1 verse, 2 hook, 3 verse, 4 outro."""
    secs = arr["sections"]
    for i, sec in enumerate(secs):
        v = sec["vocals"]
        v["lead"]["on"] = i in lead
        if i in lead:
            v["lead"]["lyrics"] = f"line one of section {i}\nline two of section {i}"
        v["adlibs"]["on"] = i in adlibs
        v["adlibs"]["cue"] = "yeah, uh"
        v["vocalisms"]["on"] = i in oohs
    return arr


def vocal_song(
    client, adlibs=(1, 2), lead=(1, 2), oohs=(2,), layers=("lead", "adlibs", "vocalisms")
):
    sid = client.post("/api/projects", json={"title": "Voices", "subgenre": "trap"}).json()["id"]
    a = template("short_32").model_dump()
    # sections: 0 intro, 1 verse, 2 hook, 3 verse, 4 outro
    plan(a, lead=lead, adlibs=adlibs, oohs=oohs)
    assert client.put(f"/api/projects/{sid}/arrangement", json=a).status_code == 200
    brief = client.get(f"/api/projects/{sid}").json()["brief"]
    brief["vocals"] = {"layers": list(layers), "voice": "deep_male"}
    assert client.put(f"/api/projects/{sid}/brief", json=brief).status_code == 200
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    song = wait_ok(client, sid)
    return sid, song["takes"][0]


def lane_audio(client, sid, take, lane):
    data, sr = read_take(client, sid, take, lane)
    return data, sr


def energy(data, sr, bar_from, bar_to, bars=32):
    n = len(data)
    a, b = int(n * (bar_from - 1) / bars), int(n * bar_to / bars)
    return float(np.sqrt(np.mean(data[a:b] ** 2)))


def newest(song, parent):
    return [t for t in song["takes"] if t["parent"] == parent][-1]


def make_vocals(client, sid, take_id, **body):
    r = client.post(f"/api/projects/{sid}/takes/{take_id}/vocals", json=body)
    assert r.status_code == 202, r.text
    return wait_ok(client, sid)


# ---- plan and phrases ------------------------------------------------------------------------------


@pytest.mark.parametrize("subgenre", sorted(SUBGENRE_LABELS))
def test_vocal_phrases_pass_the_banned_word_filter(subgenre):
    texts = [v[1] for v in VOICE_PRESETS.values()]
    for table in (LEAD_DELIVERY, ADLIB_DENSITY, ADLIB_DELIVERY, VOCALISM_KIND, VOCALISM_DELIVERY):
        texts += [v[1] for v in table.values()]
    for t in texts:
        assert find_banned(t, subgenre) == [], (t, subgenre)


def test_plan_follows_the_sections_and_orders_layers_lead_first():
    a = plan(template("short_32").model_dump())
    arr = Arrangement.model_validate(a)
    steps = plan_steps(arr, ["lead", "adlibs", "vocalisms"])
    assert [(s.layer, s.start, s.end) for s in steps] == [
        ("lead", 5, 12), ("lead", 13, 20), ("lead", 21, 28),
        ("adlibs", 13, 20), ("adlibs", 21, 28),
        ("vocalisms", 21, 28),
    ]  # fmt: skip
    assert steps[0].lyrics.startswith("[Verse]\nline one")
    assert steps[1].lyrics.startswith("[Chorus]")
    assert steps[3].lyrics.splitlines()[1] == "(yeah)"


def test_plan_only_uses_layers_the_brief_turned_on():
    arr = Arrangement.model_validate(plan(template("short_32").model_dump()))
    steps = plan_steps(arr, ["lead"])
    assert {s.layer for s in steps} == {"lead"}


def test_plan_refuses_a_lead_without_lyrics_and_names_the_section():
    a = template("short_32").model_dump()
    a["sections"][1]["vocals"]["lead"]["on"] = True
    with pytest.raises(ProjectError, match=r"Verse \(bars 5–12\): write the lead lyrics"):
        plan_steps(Arrangement.model_validate(a), ["lead"])


def test_plan_refuses_when_nothing_is_on():
    arr = Arrangement.model_validate(template("short_32").model_dump())
    with pytest.raises(ProjectError, match="vocal plan"):
        plan_steps(arr, ["lead", "adlibs", "vocalisms"])


def test_same_as_needs_an_earlier_section_of_equal_length():
    a = plan(template("short_32").model_dump(), lead=(2,), adlibs=(), oohs=())
    a["sections"][2]["vocals"]["lead"]["on"] = True
    a["sections"][2]["vocals"]["lead"]["same_as"] = a["sections"][4]["id"]  # later and shorter
    with pytest.raises(ProjectError, match="same as"):
        plan_steps(Arrangement.model_validate(a), ["lead"])


def test_a_region_redoes_every_section_it_touches_for_one_layer():
    arr = Arrangement.model_validate(plan(template("short_32").model_dump()))
    steps = plan_steps(arr, ["lead", "adlibs", "vocalisms"], "adlibs", Region(14, 22))
    assert [(s.layer, s.start, s.end) for s in steps] == [("adlibs", 13, 20), ("adlibs", 21, 28)]


def test_levels_must_name_a_real_lane_and_stay_in_range():
    a = template("short_32").model_dump()
    a["levels"] = {"lead": 3.0, "adlibs": -4.0}
    Arrangement.model_validate(a)
    for bad in ({"guitar": 1.0}, {"lead": 40.0}):
        a["levels"] = bad
        with pytest.raises(ValueError):
            Arrangement.model_validate(a)


def test_ready_says_what_is_missing(settings):
    assert ready(settings, "acestep-api") == (True, "")
    ok, why = ready(dataclasses.replace(settings, acestep_base_model=None), "acestep-api")
    assert not ok and "BASE_MODEL" in why
    ok, why = ready(settings, "comfyui")
    assert not ok and "ACE-Step API" in why


# ---- full runs --------------------------------------------------------------------------------------


def test_meta_has_vocal_tables_and_presets(ctx):
    client, _ = ctx
    m = client.get("/api/meta").json()
    assert m["vocals"]["available"] and {v["id"] for v in m["vocals"]["voices"]} == set(
        VOICE_PRESETS
    )
    presets = {p["id"]: p for p in m["studio"]["presets"]}
    assert presets["more_adlibs"]["job"] == "vocal" and presets["more_adlibs"]["layer"] == "adlibs"
    assert presets["more_adlibs"]["available"]


def test_meta_says_why_vocals_are_unavailable_without_the_base_model(
    settings, ace_engine, comfy_engine
):
    s = dataclasses.replace(settings, acestep_base_model=None)
    with build(s, ace_engine, comfy_engine) as client:
        m = client.get("/api/meta").json()
        assert not m["vocals"]["available"] and "BASE_MODEL" in m["vocals"]["why"]
        assert not {p["id"]: p for p in m["studio"]["presets"]}["redo_lead"]["available"]


def test_three_layers_land_in_their_own_lanes_in_one_voice(ctx):
    client, ace = ctx
    sid, base = vocal_song(client)
    before = len(ace.state.fake["submitted"])
    song = make_vocals(client, sid, base["id"])
    take = newest(song, base["id"])
    assert take["status"] == "ok", take["error"]
    assert set(take["lanes"]) == {"drums", "music", "lead", "adlibs", "vocalisms"}
    assert (
        take["edit"]["steps_done"] == take["edit"]["steps_total"] == 5
        and take["edit"]["failed"] == []
    )

    jobs = ace.state.fake["submitted"][before:]
    assert [j["task_type"] for j in jobs] == ["lego"] * 5
    assert [j["track_name"] for j in jobs] == [
        "vocals",
        "vocals",
        "backing_vocals",
        "backing_vocals",
        "backing_vocals",
    ]
    assert all(j["task_type"] == "lego" for j in jobs)
    # one voice: every job has the same voice words and the same seed
    assert all("deep male" in j["prompt"] for j in jobs)
    assert len({j["seed"] for j in jobs}) == 1
    # no job asks for vocals in an "instrumental, no vocals" caption
    assert not any("no vocals" in j["prompt"] for j in jobs)

    for lane, bars in (("lead", (5, 20)), ("adlibs", (13, 20)), ("vocalisms", (13, 20))):
        data, sr = lane_audio(client, sid, take, lane)
        assert energy(data, sr, *bars) > 0.01, lane
        assert energy(data, sr, 1, 4) < 1e-4, lane  # the intro stays empty
        assert energy(data, sr, 29, 32) < 1e-4, lane
    # lead only in the verse and hook it was planned for, not in the second verse
    lead, sr = lane_audio(client, sid, take, "lead")
    assert energy(lead, sr, 21, 28) < 1e-4
    # the beat is unchanged
    for lane in ("drums", "music"):
        a, _ = read_take(client, sid, base, lane)
        b, _ = read_take(client, sid, take, lane)
        assert np.array_equal(a, b)


def test_layers_hear_the_layers_made_before_them(ctx):
    client, ace = ctx
    sid, base = vocal_song(client, lead=(2,), adlibs=(2,), oohs=(2,))
    before = len(ace.state.fake["submitted"])
    make_vocals(client, sid, base["id"])
    jobs = ace.state.fake["submitted"][before:]
    assert [j["track_name"] for j in jobs] == ["vocals", "backing_vocals", "backing_vocals"]
    assert "[Chorus]" in jobs[0]["lyrics"] and jobs[1]["lyrics"].startswith("[Chorus]\n(yeah)")


def test_redoing_hook_ad_libs_leaves_every_other_part_unchanged(ctx):
    client, ace = ctx
    sid, base = vocal_song(client, lead=(1, 2, 3), adlibs=(2, 3), oohs=(2,))
    song = make_vocals(client, sid, base["id"])
    full = newest(song, base["id"])
    assert full["status"] == "ok", full["error"]
    r = client.post(
        f"/api/projects/{sid}/takes/{full['id']}/vocals",
        json={"preset": "more_adlibs", "start_bar": 13, "end_bar": 20, "count": 1},
    )
    assert r.status_code == 202, r.text
    song = wait_ok(client, sid)
    redo = newest(song, full["id"])
    assert redo["status"] == "ok", redo["error"]
    assert redo["edit"]["lanes"] == ["adlibs"] and redo["edit"]["preset"] == "vocal_adlibs"

    sr = None
    for lane in ("drums", "music", "lead", "vocalisms"):
        a, sr = read_take(client, sid, full, lane)
        b, _ = read_take(client, sid, redo, lane)
        assert np.array_equal(a, b), lane  # nothing else moved
    a, sr = read_take(client, sid, full, "adlibs")
    b, _ = read_take(client, sid, redo, "adlibs")
    n = len(a)
    s, e = int(n * 12 / 32), int(n * 20 / 32)
    pad = int(sr * 0.03)
    assert np.array_equal(a[: s - pad], b[: s - pad])
    assert np.array_equal(a[e + pad :], b[e + pad :])
    assert not np.array_equal(a[s:e], b[s:e])
    # the redo asked for busy ad-libs: more cue lines than the sparse plan
    last = ace.state.fake["submitted"][-1]
    assert last["lyrics"].count("(yeah)") + last["lyrics"].count("(uh)") >= 8
    # the take it was made from is still there, unchanged
    assert client.get(f"/api/projects/{sid}").json()["takes"][0]["id"] == base["id"]


def test_same_as_copies_the_earlier_section_without_a_job(ctx):
    client, ace = ctx
    sid, base = vocal_song(client, lead=(1, 3), adlibs=(), oohs=(), layers=("lead",))
    song = client.get(f"/api/projects/{sid}").json()
    arr = song["arrangement"]
    arr["sections"][3]["vocals"]["lead"]["same_as"] = arr["sections"][1]["id"]
    assert client.put(f"/api/projects/{sid}/arrangement", json=arr).status_code == 200
    before = len(ace.state.fake["submitted"])
    song = make_vocals(client, sid, base["id"])
    take = newest(song, base["id"])
    assert take["status"] == "ok", take["error"]
    assert len(ace.state.fake["submitted"]) - before == 1  # the second verse was copied
    lead, sr = lane_audio(client, sid, take, "lead")
    n = len(lead)
    a = lead[int(n * 4 / 32) + 2000 : int(n * 12 / 32) - 2000]
    b = lead[int(n * 20 / 32) + 2000 : int(n * 28 / 32) - 2000]
    assert np.allclose(a, b, atol=1e-4)


def test_extract_path_repaints_then_extracts(settings, ace_engine, comfy_engine, ace_app):
    s = dataclasses.replace(settings, vocal_path="extract")
    with build(s, ace_engine, comfy_engine) as client:
        sid, base = vocal_song(client, lead=(2,), adlibs=(), oohs=(), layers=("lead",))
        before = len(ace_app.state.fake["submitted"])
        song = make_vocals(client, sid, base["id"])
        take = newest(song, base["id"])
        assert take["status"] == "ok", take["error"]
        jobs = ace_app.state.fake["submitted"][before:]
        assert [j["task_type"] for j in jobs] == ["repaint", "extract"]
        assert jobs[1]["track_name"] == "vocals"
        lead, sr = lane_audio(client, sid, take, "lead")
        assert energy(lead, sr, 13, 20) > 0.01


def test_a_failed_step_is_skipped_and_the_rest_are_kept(settings, comfy_engine):
    ace = make_acestep_app(fail_labels=("lego/backing_vocals",))
    from hiphop_studio.engines.acestep_engine import AceStepEngine

    eng = AceStepEngine(settings, http=TestClient(ace), poll_s=0.0)
    with build(settings, eng, comfy_engine) as client:
        sid, base = vocal_song(client)
        song = make_vocals(client, sid, base["id"])
        take = newest(song, base["id"])
        assert take["status"] == "ok"
        assert len(take["edit"]["failed"]) == 3 and take["edit"]["steps_done"] == 5
        lead, sr = lane_audio(client, sid, take, "lead")
        assert energy(lead, sr, 13, 20) > 0.01


def test_everything_failing_marks_the_take_failed(settings, comfy_engine):
    from hiphop_studio.engines.acestep_engine import AceStepEngine

    ace = make_acestep_app(fail_labels=("lego",))
    eng = AceStepEngine(settings, http=TestClient(ace), poll_s=0.0)
    with build(settings, eng, comfy_engine) as client:
        sid, base = vocal_song(client, adlibs=(), oohs=(), layers=("lead",))
        song = make_vocals(client, sid, base["id"])
        take = newest(song, base["id"])
        assert take["status"] == "failed" and "Lead" in take["error"]


def test_bad_requests_are_refused_before_any_take_exists(ctx):
    client, _ = ctx
    sid, base = vocal_song(client, lead=(), adlibs=(), oohs=())
    r = client.post(f"/api/projects/{sid}/takes/{base['id']}/vocals", json={})
    assert r.status_code == 409 and "vocal plan" in r.json()["detail"]
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/vocals",
        json={"preset": "harder_drums", "start_bar": 1, "end_bar": 4},
    )
    assert r.status_code == 409
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/vocals", json={"preset": "more_adlibs"}
    )
    assert r.status_code == 409
    assert len(client.get(f"/api/projects/{sid}").json()["takes"]) == 1


# ---- clear, own lead, render, export --------------------------------------------------------------


def test_clear_silences_a_layer_in_a_region_without_ai(ctx):
    client, ace = ctx
    sid, base = vocal_song(client, lead=(2,), adlibs=(), oohs=(), layers=("lead",))
    song = make_vocals(client, sid, base["id"])
    full = newest(song, base["id"])
    before = len(ace.state.fake["submitted"])
    r = client.post(
        f"/api/projects/{sid}/takes/{full['id']}/vocals/clear",
        json={"layer": "lead", "start_bar": 13, "end_bar": 16},
    )
    assert r.status_code == 201, r.text
    song = wait_ok(client, sid)
    take = newest(song, full["id"])
    assert take["status"] == "ok" and len(ace.state.fake["submitted"]) == before
    lead, sr = lane_audio(client, sid, take, "lead")
    assert energy(lead, sr, 14, 15) < 1e-4 and energy(lead, sr, 17, 19) > 0.01
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/vocals/clear",
        json={"layer": "lead", "start_bar": 1, "end_bar": 2},
    )
    assert r.status_code == 409 and "no Lead vocal" in r.json()["detail"]


def wav(seconds=6.0, sr=44100) -> bytes:
    t = np.arange(int(seconds * sr)) / sr
    buf = io.BytesIO()
    sf.write(buf, (0.3 * np.sin(2 * np.pi * 220 * t)).astype("float32"), sr, format="WAV")
    return buf.getvalue()


def test_own_lead_is_placed_on_the_grid_and_the_beat_is_untouched(ctx):
    client, _ = ctx
    sid, base = vocal_song(client)
    r = client.post(
        f"/api/projects/{sid}/assets?kind=vocal",
        files={"file": ("my lead.wav", wav(), "audio/wav")},
    )
    assert r.status_code == 201, r.text
    name = r.json()["name"]
    assert name.startswith("vocal_") and r.json()["kind"] == "vocal"
    kinds = {a["name"]: a["kind"] for a in client.get(f"/api/projects/{sid}/assets").json()}
    assert kinds[name] == "vocal"
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/own-lead",
        json={"asset": name, "start_bar": 9, "gain_db": 0},
    )
    assert r.status_code == 201, r.text
    song = wait_ok(client, sid)
    take = newest(song, base["id"])
    assert take["status"] == "ok", take["error"]
    lead, sr = lane_audio(client, sid, take, "lead")
    assert energy(lead, sr, 1, 8) < 1e-5 and energy(lead, sr, 9, 10) > 0.05
    d0, _ = read_take(client, sid, base, "drums")
    d1, _ = read_take(client, sid, take, "drums")
    assert np.array_equal(d0, d1)
    bad = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/own-lead", json={"asset": "vocal_nothing.wav"}
    )
    assert bad.status_code == 409


def test_vocal_lanes_are_mixed_and_exported_as_five_stems(ctx):
    client, _ = ctx
    sid, base = vocal_song(client)
    song = make_vocals(client, sid, base["id"])
    take = newest(song, base["id"])
    r = client.get(f"/api/projects/{sid}/takes/{take['id']}/stems")
    assert r.status_code == 200
    import zipfile

    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    for part in ("drums", "music", "lead-vocal", "ad-libs", "vocalisms"):
        assert any(part in n for n in names), (part, names)
    assert "song.json" in names


def test_lane_levels_change_the_render_and_not_the_lanes(ctx):
    client, _ = ctx
    sid, base = vocal_song(client)
    song = make_vocals(client, sid, base["id"])
    take = newest(song, base["id"])
    url = f"/api/projects/{sid}/takes/{take['id']}/audio"
    r1 = client.get(url)
    assert r1.status_code == 200
    arr = client.get(f"/api/projects/{sid}").json()["arrangement"]
    arr["levels"] = {"lead": -12.0, "adlibs": -12.0, "vocalisms": -12.0}
    assert client.put(f"/api/projects/{sid}/arrangement", json=arr).status_code == 200
    r2 = client.get(url)
    assert r2.status_code == 200 and r1.content != r2.content
    d1, sr = sf.read(io.BytesIO(r1.content), always_2d=True)
    d2, _ = sf.read(io.BytesIO(r2.content), always_2d=True)
    assert d1.shape == d2.shape


# ---- lyrics from the Studio, and the vocals switch -------------------------------------------------


def test_studio_lyrics_decide_where_the_lead_sings(ctx):
    client, ace = ctx
    # the plan has the lead off everywhere and only the brief's ad-libs layer on
    sid, base = vocal_song(client, lead=(), adlibs=(2,), oohs=(), layers=("adlibs",))
    secs = client.get(f"/api/projects/{sid}").json()["arrangement"]["sections"]
    lyrics = {secs[1]["id"]: "first verse line\nsecond verse line", secs[2]["id"]: "the hook  "}
    before = len(ace.state.fake["submitted"])
    song = make_vocals(client, sid, base["id"], lyrics=lyrics)
    take = newest(song, base["id"])
    assert take["status"] == "ok", take["error"]
    assert take["edit"]["label"] == "Vocals from your lyrics"
    # what was sung is kept on the take, trimmed, so the Studio shows it next time
    assert take["lyrics"] == {secs[1]["id"]: lyrics[secs[1]["id"]], secs[2]["id"]: "the hook"}

    jobs = ace.state.fake["submitted"][before:]
    leads = [j for j in jobs if j["track_name"] == "vocals"]
    assert [j["lyrics"] for j in leads] == [
        "[Verse]\nfirst verse line\nsecond verse line",
        "[Chorus]\nthe hook",
    ]
    assert any(j["track_name"] == "backing_vocals" for j in jobs)  # ad-libs still follow the plan
    lead, sr = lane_audio(client, sid, take, "lead")
    assert energy(lead, sr, 5, 20) > 0.01
    assert energy(lead, sr, 21, 28) < 1e-4  # no words, no lead
    # the plan in the Arrange step is not changed by the Studio
    after = client.get(f"/api/projects/{sid}").json()["arrangement"]["sections"]
    assert after[1]["vocals"]["lead"]["lyrics"] == ""


def test_studio_lyrics_are_carried_to_later_edits_and_refused_when_empty(ctx):
    client, _ = ctx
    sid, base = vocal_song(client, lead=(), adlibs=(), oohs=(), layers=("lead",))
    url = f"/api/projects/{sid}/takes/{base['id']}/vocals"
    secs = client.get(f"/api/projects/{sid}").json()["arrangement"]["sections"]
    empty = client.post(url, json={"lyrics": {secs[1]["id"]: "   "}})
    assert empty.status_code == 409 and "at least one section" in empty.text
    stranger = client.post(url, json={"lyrics": {"nope": "words"}})
    assert stranger.status_code == 409
    song = make_vocals(client, sid, base["id"], lyrics={secs[2]["id"]: "hook words"})
    take = newest(song, base["id"])
    r = client.put(f"/api/projects/{sid}/takes/{take['id']}/vocals/on", json={"on": False})
    assert r.status_code == 200
    client.post(
        f"/api/projects/{sid}/takes/{take['id']}/vocals/clear",
        json={"layer": "lead", "start_bar": 1, "end_bar": 2},
    )
    cleared = newest(wait_ok(client, sid), take["id"])
    assert cleared["lyrics"] == {secs[2]["id"]: "hook words"}
    assert cleared["muted"] == ["adlibs", "lead", "vocalisms"]  # the switch rides along to edits


def test_new_vocals_are_heard_even_over_a_version_with_vocals_off(ctx):
    client, _ = ctx
    sid, base = vocal_song(client, lead=(1,), adlibs=(), oohs=(), layers=("lead",))
    first = newest(make_vocals(client, sid, base["id"]), base["id"])
    client.put(f"/api/projects/{sid}/takes/{first['id']}/vocals/on", json={"on": False})
    secs = client.get(f"/api/projects/{sid}").json()["arrangement"]["sections"]
    again = newest(
        make_vocals(client, sid, first["id"], lyrics={secs[1]["id"]: "new words"}), first["id"]
    )
    assert again["status"] == "ok", again["error"]
    assert again["muted"] == []


def test_the_vocals_switch_needs_vocal_lanes(ctx):
    client, _ = ctx
    sid, base = vocal_song(client)  # a beat take: no vocal lanes yet
    r = client.put(f"/api/projects/{sid}/takes/{base['id']}/vocals/on", json={"on": False})
    assert r.status_code == 409 and "no vocals" in r.text


def test_generating_again_from_lyrics_leaves_no_old_vocals_behind(ctx):
    client, _ = ctx
    sid, base = vocal_song(client, lead=(), adlibs=(), oohs=(), layers=("lead",))
    secs = client.get(f"/api/projects/{sid}").json()["arrangement"]["sections"]
    both = {secs[1]["id"]: "verse words", secs[2]["id"]: "hook words"}
    first = newest(make_vocals(client, sid, base["id"], lyrics=both), base["id"])
    lead, sr = lane_audio(client, sid, first, "lead")
    assert energy(lead, sr, 5, 12) > 0.01
    again = newest(
        make_vocals(client, sid, first["id"], lyrics={secs[2]["id"]: "new hook"}), first["id"]
    )
    assert again["status"] == "ok", again["error"]
    lead, sr = lane_audio(client, sid, again, "lead")
    assert energy(lead, sr, 5, 12) < 1e-4  # the verse was emptied, so its old lead is gone
    assert energy(lead, sr, 13, 20) > 0.01
