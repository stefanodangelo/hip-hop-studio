"""The Studio's section map and rearranging a song's sections."""

import numpy as np
import pytest

from hiphop_studio.fx import Timeline
from hiphop_studio.sectionmap import joins_for, rearrange_audio

from .test_arrangement_api import wait_ok
from .test_studio_api import ctx, edit, read_take, song_with_take  # noqa: F401 - fixture

# short_32 is intro 4, verse 8, hook 8, verse 8, outro 4
INTRO, VERSE, HOOK, VERSE2, OUTRO = range(5)
SWAP = [INTRO, HOOK, VERSE, VERSE2, OUTRO]  # hook first, then the verse


def test_the_same_order_gives_back_the_same_audio():
    rng = np.random.default_rng(1)
    x = rng.standard_normal((4000, 2)).astype("float32")
    spans = [(0, 1000), (1000, 2500), (2500, 4000)]
    out = rearrange_audio(x, spans, [0, 1, 2], fade=50)
    assert np.allclose(out, x, atol=1e-5)


def test_sections_move_whole_and_only_the_joins_are_faded():
    rng = np.random.default_rng(2)
    x = rng.standard_normal((4000, 2)).astype("float32")
    spans = [(0, 1000), (1000, 2000), (2000, 3000), (3000, 4000)]
    out = rearrange_audio(x, spans, [0, 2, 1, 3], fade=50)
    assert len(out) == len(x)
    assert np.array_equal(out[:950], x[:950])  # the intro before its fade
    assert np.array_equal(out[1050:1950], x[2050:2950])  # section 2 now plays second
    assert np.array_equal(out[2050:2950], x[1050:1950])
    assert np.array_equal(out[3050:], x[3050:])
    assert joins_for([0, 2, 1, 3]) == [1, 2, 3]
    assert joins_for([0, 1, 3, 2]) == [2, 3]


def sections_of(client, sid, take_id):
    song = client.get(f"/api/projects/{sid}").json()
    return next(t for t in song["takes"] if t["id"] == take_id)["sections"]


def test_fixing_the_section_map_changes_the_take_not_the_audio(ctx):  # noqa: F811
    client, _, _ = ctx
    sid, base = song_with_take(client)
    secs = base["sections"]
    assert [(s["kind"], s["bars"]) for s in secs] == [
        ("intro", 4), ("verse", 8), ("hook", 8), ("verse", 8), ("outro", 4),
    ]  # fmt: skip
    # the engine ran the intro 8 bars, so the first verse is really 4
    fixed = [dict(s) for s in secs]
    fixed[0]["bars"], fixed[1]["bars"] = 8, 4
    fixed[2]["name"] = "Big hook"
    r = client.put(f"/api/projects/{sid}/takes/{base['id']}/sections", json={"sections": fixed})
    assert r.status_code == 200, r.text
    takes = r.json()["takes"]
    assert len(takes) == 1  # no new take: the audio is the same
    got = sections_of(client, sid, base["id"])
    assert [(s["bars"], s["name"]) for s in got][:3] == [(8, ""), (4, ""), (8, "Big hook")]
    assert [s["id"] for s in got] == [s["id"] for s in secs]

    # the presets that follow sections use the fixed map: bar 9 is now in a verse ending on 12
    edit(client, sid, base["id"], preset="beat_switch", start_bar=9, end_bar=9, count=1)
    t = next(t for t in wait_ok(client, sid)["takes"] if t["parent"])
    assert (t["edit"]["start_bar"], t["edit"]["end_bar"]) == (9, 12)
    assert t["sections"] == got  # an edit keeps the map it was made on

    wrong = [dict(s) for s in secs]
    wrong[0]["bars"] = 6
    r = client.put(f"/api/projects/{sid}/takes/{base['id']}/sections", json={"sections": wrong})
    assert r.status_code == 409 and "add up to 34 bars" in r.json()["detail"]


def test_a_rearrange_moves_the_sections_audio_and_their_plan(ctx):  # noqa: F811
    client, app, _ = ctx
    sid, base = song_with_take(client)
    drums0, sr = read_take(client, sid, base, "drums")
    before = len([f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"])
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/rearrange", json={"order": SWAP, "smooth": False}
    )
    assert r.status_code == 202, r.text
    take = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == base["id"])
    assert take["status"] == "ok", take["error"]
    assert take["edit"]["kind"] == "rearrange" and take["edit"]["joins"] == [5, 13, 21]
    assert [s["kind"] for s in take["sections"]] == ["intro", "hook", "verse", "verse", "outro"]
    old = {s["id"]: s for s in base["sections"]}
    assert all(s["id"] in old for s in take["sections"])  # lyrics follow the section by its id
    after = len([f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"])
    assert after == before  # no engine without smoothing

    drums1, _ = read_take(client, sid, take, "drums")
    tl = Timeline(len(drums0), 32, sr)
    half = int(sr * 0.024 / 2) + 4
    # the hook (bars 13-20) now plays from bar 5, the same audio
    s_new, s_old, m = tl.bar_start(5), tl.bar_start(13), tl.bar_start(21) - tl.bar_start(13)
    assert np.array_equal(
        drums1[s_new + half : s_new + m - half], drums0[s_old + half : s_old + m - half]
    )
    assert np.array_equal(drums1[: s_new - half], drums0[: s_new - half])  # the intro is untouched
    assert len(drums1) == len(drums0)


def test_smoothing_repaints_the_bars_around_each_join(ctx):  # noqa: F811
    client, app, _ = ctx
    sid, base = song_with_take(client)
    drums0, sr = read_take(client, sid, base, "drums")
    before = len([f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"])
    r = client.post(f"/api/projects/{sid}/takes/{base['id']}/rearrange", json={"order": SWAP})
    assert r.status_code == 202, r.text
    take = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == base["id"])
    assert take["status"] == "ok", take["error"]
    e = take["edit"]
    assert e["smooth"] and e["steps_done"] == e["steps_total"] == 3 and not e["failed"], e
    assert [x["bar"] for x in e["smoothed"]] == [5, 13, 21]
    sent = [f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"][before:]
    assert len(sent) == 3
    bar = 240 / 140
    # each join repaints the bar before it and the bar after it, with a bar of context each side
    assert float(sent[0]["repainting_start"]) == pytest.approx(bar, abs=0.01)
    assert float(sent[0]["repainting_end"]) == pytest.approx(3 * bar, abs=0.01)
    assert "seamless transition into the hook" in sent[0]["prompt"]

    # away from the joins the moved hook is still the hook's own audio
    drums1, _ = read_take(client, sid, take, "drums")
    tl = Timeline(len(drums0), 32, sr)
    half = int(sr * 0.024 / 2) + 4  # the crossfades reach just past the repainted bars
    a, b = tl.bar_start(6) + half, tl.bar_start(12) - half
    assert np.array_equal(
        drums1[a:b], drums0[tl.bar_start(14) + half : tl.bar_start(14) + half + (b - a)]
    )


def test_bad_rearranges_are_refused_with_a_reason(ctx):  # noqa: F811
    client, _, _ = ctx
    sid, base = song_with_take(client)
    url = f"/api/projects/{sid}/takes/{base['id']}/rearrange"
    r = client.post(url, json={"order": [0, 1, 2, 3, 4]})
    assert r.status_code == 409 and "already" in r.json()["detail"]
    r = client.post(url, json={"order": [0, 7]})
    assert r.status_code == 409 and "sections the song has" in r.json()["detail"]
    r = client.post(url, json={"order": [0]})  # the intro alone is 4 bars: allowed, but not 2
    assert r.status_code == 202
    r = client.post(url, json={"order": [1, 2, 3], "fresh": [5]})
    assert r.status_code == 409 and "one of the sections" in r.json()["detail"]


def test_repeating_and_leaving_out_sections_changes_the_length():
    rng = np.random.default_rng(3)
    x = rng.standard_normal((3010, 2)).astype("float32")  # 3 sections and a 10-sample tail
    spans = [(0, 1000), (1000, 2000), (2000, 3000)]
    longer = rearrange_audio(x, spans, [0, 1, 1, 2], fade=50)
    assert len(longer) == 4010
    assert np.array_equal(longer[2050:2950], x[1050:1950])  # the repeat is the same audio
    assert np.array_equal(longer[-10:], x[-10:])
    shorter = rearrange_audio(x, spans, [0, 2], fade=50)
    assert len(shorter) == 2010
    assert np.array_equal(shorter[1050:1950], x[2050:2950])


def test_adding_a_new_section_extends_the_song(ctx):  # noqa: F811
    client, app, _ = ctx
    sid, base = song_with_take(client)
    lead_free = base["sections"]
    before = len([f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"])
    # a second hook after the first, made as new music: 32 bars become 40
    order = [INTRO, VERSE, HOOK, HOOK, VERSE2, OUTRO]
    r = client.post(
        f"/api/projects/{sid}/takes/{base['id']}/rearrange",
        json={"order": order, "fresh": [3]},
    )
    assert r.status_code == 202, r.text
    take = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == base["id"])
    assert take["status"] == "ok", take["error"]
    assert take["bars"] == 40 and take["edit"]["label"] == "Add a section"
    kinds = [s["kind"] for s in take["sections"]]
    assert kinds == ["intro", "verse", "hook", "hook", "verse", "outro"]
    assert take["sections"][3]["id"] not in {s["id"] for s in lead_free}  # new music, new id
    steps = take["edit"]["steps"]
    # the new hook is made fresh; the joins around it come with that, the rest stay as they were
    assert [(s["kind"], s["start"], s["end"]) for s in steps] == [("fresh", 21, 28)]
    sent = [f for f in app.state.fake["submitted"] if f.get("task_type") == "repaint"][before:]
    assert len(sent) == 1 and "a new part in the same sound" in sent[0]["prompt"]
    drums, sr = read_take(client, sid, take, "drums")
    assert abs(len(drums) - 40 * 240 / 140 * sr) < 2
    exp = client.get(f"/api/projects/{sid}/takes/{take['id']}/export?format=wav")
    assert exp.status_code == 200

    # and taking it out again: back to 32 bars, with the join smoothed
    r = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/rearrange", json={"order": [0, 1, 2, 4, 5]}
    )
    assert r.status_code == 202, r.text
    t2 = next(t for t in wait_ok(client, sid)["takes"] if t["parent"] == take["id"])
    assert t2["status"] == "ok" and t2["bars"] == 32 and t2["edit"]["label"] == "Remove a section"
    assert [(s["kind"], s["start"]) for s in t2["edit"]["steps"]] == [("join", 20)]
