"""The `hhs` song commands, run through `cli.main` against the real app on the fake engines."""

import json

import pytest
from fastapi.testclient import TestClient

from hiphop_studio import cli, cli_remote
from hiphop_studio.api import create_app
from hiphop_studio.client import HhsClient

from .test_sketch_api import FakeProcess


@pytest.fixture
def hhs(settings, ace_engine, comfy_engine, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HHS_HOME", str(tmp_path / "hhs-home"))
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as c:
        monkeypatch.setattr(cli_remote, "make_client", lambda url, token: HhsClient(http=c))

        def run(*argv, expect=0):
            code = cli.main(list(argv))
            out = capsys.readouterr()
            assert code == expect, (out.out, out.err)
            return out

        def js(*argv, expect=0):
            out = run(*argv, "--json", expect=expect)
            return json.loads(out.out if expect == 0 else out.err)

        run.json = js
        yield run


def new_song(hhs):
    return hhs.json("song", "new", "Night Shift", "--template", "short_32")["id"]


def test_a_song_from_nothing_to_takes(hhs):
    out = hhs("song", "new", "Night Shift", "--subgenre", "trap", "--template", "short_32")
    assert "created and selected" in out.out and "verse1" in out.out
    assert hhs.json("song", "list")[0]["title"] == "Night Shift"
    hhs("brief", "set", "bpm=142", "instruments=piano,cello", "vocals.voice=deep_male")
    brief = hhs.json("brief", "show")
    assert brief["bpm"] == 142 and brief["instruments"] == ["piano", "cello"]
    assert brief["vocals"]["voice"] == "deep_male"
    hhs("event", "add", "beat_stop", "--bar", "12", "--length-beats", "4")
    started = hhs.json("gen", "song", "--takes", "1")
    assert started["new_takes"][0]["kind"] == "song"
    waited = hhs.json("wait")
    assert waited["done"] and waited["ok"] and not waited["failed"]
    report = hhs.json("analyze")
    assert report["events"][0]["status"] == "ok" and "bar_db" not in report["levels"]["mix"]
    text = hhs("analyze").out
    assert "beat" in text.lower() and "Measured" in text


def test_commands_before_a_song_exists_explain_what_to_do(hhs):
    err = hhs.json("takes", "list", expect=2)
    assert "No song chosen" in err["error"] and err["kind"] == "invalid" and err["hint"]


def test_a_missing_app_exits_3(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("HHS_HOME", str(tmp_path))
    code = cli.main(["status", "--url", "http://127.0.0.1:9"])
    assert code == 3 and "not running" in capsys.readouterr().err


def test_bad_input_exits_2_and_changes_nothing(hhs):
    new_song(hhs)
    before = hhs.json("brief", "show")
    hhs("brief", "set", "bpm=999", expect=2)
    hhs("brief", "set", "tempo=90", expect=2)
    hhs("brief", "set", "nonsense", expect=2)
    hhs("event", "add", "beat_stop", "--bar", "99", expect=2)
    assert hhs.json("brief", "show") == before


def test_sections_events_levels_and_template(hhs):
    new_song(hhs)
    hhs("sections", "set", "intro:4,verse:8:First,hook:8,verse:8")
    shown = hhs.json("sections", "show")
    assert [s["label"] for s in shown] == ["intro", "verse1", "hook", "verse2"]
    added = hhs.json("event", "add", "drop_out", "--bar", "5")
    hhs("event", "rm", added["id"])
    hhs("event", "rm", "nope", expect=2)
    hhs("level", "drums", "-3")
    hhs("template", "loop_16")
    assert hhs.json("song", "show")["total_bars"] == 16


def test_edit_copy_and_discard_through_the_cli(hhs):
    new_song(hhs)
    hhs("gen", "song", "--takes", "1", "--wait")
    edit = hhs.json("edit", "harder_drums", "--section", "verse1", "--count", "1", "--wait")
    assert edit["ok"][0]["edit"]["start_bar"] == 5
    hhs("copy", "--from", "verse1", "--to", "verse2", "--take", "1", "--wait")
    hhs("takes", "discard", "2")
    takes = hhs.json("takes", "list")
    assert [t["rating"] for t in takes] == [None, "discard", None]
    hhs("takes", "delete", "2", expect=2)  # needs --yes
    hhs("takes", "delete", "2", "--yes")
    assert len(hhs.json("takes", "list")) == 2
    hhs("edit", "harder_drums", "--section", "bridge", expect=2)
    hhs("edit", "harder_drums", expect=2)  # no place given


def test_keep_is_a_cli_command_for_the_user(hhs):
    new_song(hhs)
    hhs("gen", "song", "--takes", "1", "--wait")
    hhs("takes", "keep", "1")
    assert hhs.json("song", "show")["kept"]


def test_vocal_plan_lyrics_and_check(hhs, tmp_path):
    new_song(hhs)
    verse = "\n".join(["We run the night and we never look back"] * 8)
    hhs("vocals", "plan", "verse1", "lead", "--lyrics", verse)
    hhs("vocals", "plan", "hook", "adlibs", "--cue", "yeah, uh")
    assert hhs.json("lyrics", "show")["verse1"].startswith("We run")
    checked = hhs.json("lyrics", "check")
    assert checked["sections"][0]["section"] == "verse1" and not checked["needs_work"]
    path = tmp_path / "dense.txt"
    path.write_text(
        "[verse1]\n" + "I was walking down the street thinking about everything I wanted\n" * 6
    )
    dense = hhs.json("lyrics", "check", "--file", str(path))
    assert dense["needs_work"] == ["verse1"]
    hhs("vocals", "plan", "hook", "adlibs", "--off")


def test_overview_and_export_write_files(hhs, tmp_path):
    pytest.importorskip("PIL")
    new_song(hhs)
    hhs("gen", "song", "--takes", "1", "--wait")
    png = hhs.json("overview", "--out", str(tmp_path / "o.png"))
    assert (tmp_path / "o.png").read_bytes()[:4] == b"\x89PNG" and png["take"]["number"] == 1
    wav = hhs.json("export", "--out", str(tmp_path / "x"))
    assert wav["file"].endswith(".wav")
    zip_ = hhs.json("export", "--stems", "--out", str(tmp_path / "x"))
    assert zip_["file"].endswith(".zip")


def test_options_and_status(hhs):
    assert "edits" in hhs.json("options")["topics"]
    assert any(p["id"] == "harder_drums" for p in hhs.json("options", "edits")["presets"])
    new_song(hhs)
    assert hhs.json("status")["song"]["title"] == "Night Shift"


def test_a_wait_that_times_out_exits_6(hhs):
    new_song(hhs)
    hhs("gen", "song", "--takes", "1")
    code = cli.main(["wait", "--timeout", "0"])
    assert code in (0, 6)  # fakes can finish before the first look; never an error
    hhs("wait", "--timeout", "60")


def test_parsing_helpers():
    assert cli_remote.parse_assignments(["bpm=140", "vocals.layers=lead,adlibs", "swing=null"]) == {
        "bpm": 140,
        "vocals": {"layers": ["lead", "adlibs"]},
        "swing": None,
    }
    assert cli_remote.parse_sections("intro:4,verse:16:Run it") == [
        {"kind": "intro", "bars": 4, "name": ""},
        {"kind": "verse", "bars": 16, "name": "Run it"},
    ]
    assert cli_remote.read_text("a\\nb") == "a\nb"
