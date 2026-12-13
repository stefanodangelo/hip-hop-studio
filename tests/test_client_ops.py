"""The HTTP client and the shared operations, run against the real app on the fake engines."""

import zipfile

import pytest
from fastapi.testclient import TestClient

from hiphop_studio import ops
from hiphop_studio.api import create_app
from hiphop_studio.client import HhsClient, HhsError

from .test_sketch_api import FakeProcess


@pytest.fixture
def client(settings, ace_engine, comfy_engine, tmp_path, monkeypatch):
    monkeypatch.setenv("HHS_HOME", str(tmp_path / "hhs-home"))
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as c:
        yield HhsClient(http=c)


def make_song(client, template="short_32", title="Night Shift", subgenre="trap"):
    song = client.create_song(title, subgenre)
    ops.apply_template(client, song["id"], template)
    return song["id"]


def finish(client, sid, **kw):
    result = ops.wait_for_takes(client, sid, timeout_s=90, poll_s=0.05, **kw)
    assert result["done"], result
    return result


# -- errors ----------------------------------------------------------------------------------------
def test_an_app_that_is_not_running_is_unreachable_with_a_hint():
    with pytest.raises(HhsError) as e:
        HhsClient("http://127.0.0.1:9", timeout=1.0).health()
    assert e.value.kind == "unreachable" and e.value.exit_code == 3 and "hhs serve" in str(e.value)


def test_errors_map_to_exit_codes(client):
    with pytest.raises(HhsError) as e:
        client.song("no-such-song")
    assert e.value.exit_code == 2
    sid = client.create_song("x", "trap")["id"]
    with pytest.raises(HhsError) as e:  # a validation error names the field
        client.put_brief(sid, {"subgenre": "trap", "hats": ["eighths", "eighths"]})
    assert e.value.kind == "invalid" and "hats" in str(e.value)
    ops.set_sections(client, sid, [{"kind": "verse", "bars": 8}])
    client.generate_song(sid, 1)
    with pytest.raises(HhsError) as e:  # the app's own rule: too many takes waiting
        for _ in range(4):
            client.generate_song(sid, 4)
    assert e.value.kind == "refused" and e.value.exit_code == 5


# -- sections and bars -----------------------------------------------------------------------------
SECTIONS = [
    {"id": "a", "kind": "intro", "bars": 4},
    {"id": "b", "kind": "verse", "bars": 8},
    {"id": "c", "kind": "hook", "bars": 8, "name": "The Chorus"},
    {"id": "d", "kind": "verse", "bars": 8},
]


def test_sections_get_labels_and_bar_ranges():
    labelled = ops.label_sections(SECTIONS)
    assert [s["label"] for s in labelled] == ["intro", "verse1", "hook", "verse2"]
    assert [(s["first_bar"], s["last_bar"]) for s in labelled] == [
        (1, 4),
        (5, 12),
        (13, 20),
        (21, 28),
    ]


@pytest.mark.parametrize(
    ("section", "bars", "want"),
    [
        ("verse2", None, (21, 28)),
        ("Verse 1", None, (5, 12)),
        ("hook", None, (13, 20)),
        ("hook1", None, (13, 20)),  # one hook: hook1 still finds it
        ("the chorus", None, (13, 20)),  # by its name
        (None, "5-8", (5, 8)),
        (None, "9", (9, 9)),
        (None, "9..12", (9, 12)),
    ],
)
def test_selection_from_a_section_or_bars(section, bars, want):
    assert ops.resolve_selection(ops.label_sections(SECTIONS), section, bars) == want


@pytest.mark.parametrize(
    ("section", "bars", "why"),
    [
        ("verse", None, "No section"),  # the kind repeats, so the bare kind is ambiguous
        ("bridge", None, "No section"),
        (None, "25-40", "outside the song"),
        (None, "8-5", "backwards"),
        (None, "abc", "Bars should look like"),
        ("hook", "1-4", "not both"),
        (None, None, "Say where"),
    ],
)
def test_bad_selections_say_what_is_wrong(section, bars, why):
    with pytest.raises(HhsError) as e:
        ops.resolve_selection(ops.label_sections(SECTIONS), section, bars)
    assert why in str(e.value) and e.value.kind == "invalid"


def test_error_for_a_missing_section_lists_the_real_ones():
    with pytest.raises(HhsError) as e:
        ops.find_section(ops.label_sections(SECTIONS), "bridge")
    assert "verse1 (bars 5-12)" in str(e.value)


# -- songs -----------------------------------------------------------------------------------------
def test_song_is_found_by_id_title_or_current(client):
    a = client.create_song("Night Shift", "trap")["id"]
    b = client.create_song("Day Shift", "boom_bap")["id"]
    assert ops.resolve_song(client, a) == a
    assert ops.resolve_song(client, "day shift") == b
    assert ops.resolve_song(client, "night") == a
    with pytest.raises(HhsError):
        ops.resolve_song(client, "shift")  # two matches
    with pytest.raises(HhsError):
        ops.resolve_song(client)  # no current song, two songs
    ops.use_song(b)
    assert ops.resolve_song(client) == b


def test_patch_brief_changes_some_fields_and_keeps_the_rest(client):
    sid = client.create_song("x", "trap")["id"]
    before = client.song(sid)["brief"]
    after = ops.patch_brief(client, sid, {"swing": 20, "instruments": ["piano", "cello"]})[
        "brief"
    ]
    assert after["swing"] == 20 and after["instruments"] == ["piano", "cello"]
    assert after["lead"] == "piano" and after["bpm"] == before["bpm"]
    after = ops.patch_brief(client, sid, {"instruments": ["cello"]})["brief"]
    assert after["lead"] == "cello"  # the old lead left, so the first instrument leads
    after = ops.patch_brief(client, sid, {"vocals": {"voice": "deep_male"}})["brief"]
    assert after["vocals"]["voice"] == "deep_male"
    with pytest.raises(HhsError) as e:
        ops.patch_brief(client, sid, {"tempo": 90})
    assert "not a Brief field" in str(e.value)
    with pytest.raises(HhsError):
        ops.patch_brief(client, sid, {"instruments": ["piano", "cello", "harp", "flute"]})


def test_summary_is_small_and_names_sections(client):
    sid = make_song(client)
    s = ops.song_summary(client.song(sid))
    assert [x["label"] for x in s["sections"]] == ["intro", "verse1", "hook", "verse2", "outro"]
    assert s["total_bars"] == 32 and s["events"] == [] and "brief" not in s
    assert "brief" in ops.song_summary(client.song(sid), ["brief"])


# -- arrangement -----------------------------------------------------------------------------------
def test_events_are_added_and_removed(client):
    sid = make_song(client)
    song, event = ops.add_event(client, sid, "beat_stop", 12, length_beats=4)
    assert event["type"] == "beat_stop" and event["bar"] == 12 and event["id"]
    song, riser = ops.add_event(client, sid, "riser", 13, length_beats=None, length_bars=1)
    assert [e["type"] for e in ops.song_summary(song)["events"]] == ["beat_stop", "riser"]
    saved = ops.remove_event(client, sid, event["id"])
    assert [e["id"] for e in saved["arrangement"]["events"]] == [riser["id"]]
    with pytest.raises(HhsError) as e:
        ops.add_event(client, sid, "beat_stop", 40)  # past the end of a 32-bar song
    assert e.value.kind == "invalid" and "past the end" in str(e.value)
    with pytest.raises(HhsError):
        ops.remove_event(client, sid, "nope")


def test_changing_sections_keeps_events_and_vocal_plans(client):
    sid = make_song(client)
    ops.set_vocal_plan(client, sid, "hook", "lead", lyrics="we run the night")
    ops.add_event(client, sid, "drop_out", 12)
    saved = ops.set_sections(
        client,
        sid,
        [
            {"kind": "intro", "bars": 4},
            {"kind": "verse", "bars": 8},
            {"kind": "hook", "bars": 8},
            {"kind": "verse", "bars": 8},
            {"kind": "outro", "bars": 8},
        ],
    )
    assert saved["arrangement"]["events"][0]["bar"] == 12
    assert saved["arrangement"]["sections"][2]["vocals"]["lead"]["lyrics"] == "we run the night"


def test_vocal_plan_turns_the_layer_on_everywhere_it_is_needed(client):
    sid = make_song(client)
    song, note = ops.set_vocal_plan(client, sid, "verse1", "lead", lyrics="line one\nline two")
    lead = song["arrangement"]["sections"][1]["vocals"]["lead"]
    assert lead["on"] and lead["lyrics"].startswith("line one")
    assert client.song(sid)["brief"]["vocals"]["layers"] == ["lead"] and "lead" in note
    song, note = ops.set_vocal_plan(client, sid, "hook", "adlibs", cue="yeah, uh", density="busy")
    assert client.song(sid)["brief"]["vocals"]["layers"] == ["lead", "adlibs"]
    with pytest.raises(HhsError):
        ops.set_vocal_plan(client, sid, "hook", "lead", density="busy")  # not a lead field
    with pytest.raises(HhsError):
        ops.set_vocal_plan(client, sid, "bridge", "lead", lyrics="x")
    assert ops.lyrics_by_section(client.song(sid))["verse1"].startswith("line one")


def test_levels_are_set_and_cleared(client):
    sid = make_song(client)
    assert ops.set_level(client, sid, "drums", -3.0)["arrangement"]["levels"] == {"drums": -3.0}
    assert ops.set_level(client, sid, "drums", 0)["arrangement"]["levels"] == {}


# -- making, waiting, editing, exporting --------------------------------------------------------------
def test_a_whole_workflow_from_brief_to_export(client, tmp_path):
    sid = make_song(client)
    ops.add_event(client, sid, "beat_stop", 12, length_beats=4)
    started = ops.generate(client, sid, "song", takes=1)
    assert started["new_takes"][0]["status"] in ("queued", "running", "processing")
    done = finish(client, sid)
    take = done["ok"][0]
    assert take["kind"] == "song" and take["bars"] == 32 and not done["failed"]

    report = ops.analyze(client, sid, None)
    assert "bar_db" not in report["levels"]["mix"] and report["bars"] == 32
    assert report["events"][0]["type"] == "beat_stop" and report["events"][0]["status"] == "ok"
    assert "bar_db" in ops.analyze(client, sid, "#1", detail=True)["levels"]["mix"]

    edit = ops.edit_region(client, sid, None, preset="harder_drums", section="verse1", count=2)
    assert len(edit["new_takes"]) == 2 and edit["from_take"] == take["id"]
    assert all(t["parent"] == take["id"] for t in edit["new_takes"])
    edits = finish(client, sid)
    assert len(edits["ok"]) == 2
    child = song_edit(client, sid, edits["ok"][0]["id"])
    assert (child["start_bar"], child["end_bar"]) == (5, 12) and child["lanes"] == ["drums"]

    copy = ops.copy_section(client, sid, take["id"], source="verse1", target="verse2")
    assert copy["new_takes"][0]["edit"]["kind"] == "copy"
    finish(client, sid)

    out = ops.export_take(client, sid, take["id"], "wav", tmp_path / "out")
    assert out["file"].endswith(".wav") and out["bytes"] > 1000
    stems = ops.export_take(client, sid, take["id"], "wav", tmp_path / "out", stems=True)
    with zipfile.ZipFile(stems["file"]) as z:
        assert "song.json" in z.namelist() and any("drums" in n for n in z.namelist())


def song_edit(client, sid, take_id):
    return next(t for t in client.song(sid)["takes"] if t["id"] == take_id)["edit"]


def test_rating_only_changes_the_flag(client):
    sid = make_song(client)
    ops.generate(client, sid, "song", takes=1)
    finish(client, sid)
    assert ops.rate_take(client, sid, "1", "discard")["take"]["rating"] == "discard"
    assert ops.rate_take(client, sid, "1", None)["take"]["rating"] is None
    assert client.song(sid)["takes"][0]["status"] == "ok"  # nothing was deleted


def test_a_take_that_is_still_busy_cannot_be_edited_or_analysed(client):
    sid = make_song(client)
    ops.generate(client, sid, "song", takes=1)
    with pytest.raises(HhsError) as e:
        ops.edit_region(client, sid, "latest", preset="harder_drums", section="hook")
    assert "no finished song take" in str(e.value) or e.value.kind in ("refused", "invalid")
    finish(client, sid)


def test_wait_returns_not_done_on_timeout_instead_of_failing(client):
    sid = make_song(client)
    ops.generate(client, sid, "song", takes=1)
    seen = []
    result = ops.wait_for_takes(
        client, sid, timeout_s=0.0, on_progress=seen.append, sleep=lambda _s: None
    )
    assert result["done"] is False and result["pending"] and "Wait again" in result["next"]
    assert seen and seen[0]["total"] == 1
    finish(client, sid)


def test_finding_a_take_by_number_id_or_latest(client):
    sid = make_song(client)
    ops.generate(client, sid, "song", takes=2)
    finish(client, sid)
    song = client.song(sid)
    assert ops.find_take(song, None)["number"] == 2
    assert ops.find_take(song, "#1")["number"] == 1
    assert ops.find_take(song, song["takes"][0]["id"])["number"] == 1
    with pytest.raises(HhsError) as e:
        ops.find_take(song, "7")
    assert "takes: #1, #2" in str(e.value)
    with pytest.raises(HhsError):
        ops.find_take(song, None, kind="sketch")
