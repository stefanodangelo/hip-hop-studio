import io

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.importer import SR, analyse_audio, plan_grid
from hiphop_studio.projects import ProjectError
from hiphop_studio.sectionguess import guess_sections
from tests.fakes import FakeSeparator

from .songs import beat_track, lead_in, voice, wav_bytes
from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess
from .test_studio_api import read_take

BPM = 92
BAR = 240 / BPM


def build(settings, ace_engine, comfy_engine, separator):
    engines = {"acestep-api": ace_engine, "comfyui": comfy_engine}
    if separator:
        engines["separator"] = separator
    app = create_app(
        settings,
        engines,
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    return TestClient(app)


@pytest.fixture
def ctx(settings, ace_engine, comfy_engine):
    separator = FakeSeparator()
    with build(settings, ace_engine, comfy_engine, separator) as client:
        yield client, separator


def record(bpm=BPM, vocals=True, start=0.4) -> bytes:
    """A 16-bar "record" that starts `start` seconds before its first downbeat."""
    mix = beat_track(bpm)
    if vocals:
        bar = 240 / bpm
        mix = mix + voice(len(mix), 4 * bar, 12 * bar)
    return wav_bytes(lead_in(mix, start))


def upload(client, data: bytes, name="My Record.wav"):
    r = client.post(
        "/api/imports",
        files={"file": (name, data, "audio/wav")},
        data={"subgenre": "trap", "title": ""},
    )
    assert r.status_code == 201, r.text
    return r.json()["song"], r.json()["file"]


def do_import(client, data: bytes, bpm=None, first=None):
    song, name = upload(client, data)
    found = client.get(f"/api/projects/{song['id']}/import/analysis", params={"file": name}).json()
    r = client.post(
        f"/api/projects/{song['id']}/import",
        json={
            "file": name,
            "bpm": bpm if bpm is not None else found["bpm"],
            "first_beat_s": first if first is not None else found["first_beat_s"],
        },
    )
    assert r.status_code == 202, r.text
    song = wait_ok(client, song["id"])
    take = song["takes"][-1]
    assert take["status"] == "ok", take["error"]
    return song, take, found


def test_analysis_finds_the_tempo_the_first_bar_and_the_length(ctx):
    client, _ = ctx
    song, name = upload(client, record())
    assert song["source"] == "import" and song["import_file"] == name
    assert song["title"] == "My Record"
    found = client.get(f"/api/projects/{song['id']}/import/analysis", params={"file": name}).json()
    assert found["bpm"] == pytest.approx(BPM, abs=0.3)
    assert found["first_beat_s"] == pytest.approx(0.4, abs=0.04)
    assert found["bars"] == 16
    assert found["key"].endswith(("major", "minor"))


def test_a_corrected_tempo_is_used_for_the_first_bar():
    mix = lead_in(beat_track(BPM), 0.4)
    found = analyse_audio(mix, bpm_hint=BPM * 2)
    assert found["bpm"] == pytest.approx(BPM * 2, abs=0.5)
    assert 0 <= found["first_beat_s"] < 240 / (BPM * 2)


def test_preview_is_the_song_with_a_click(ctx):
    client, _ = ctx
    song, name = upload(client, record())
    r = client.get(
        f"/api/projects/{song['id']}/import/preview",
        params={"file": name, "bpm": BPM, "first_beat_s": 0.4},
    )
    assert r.status_code == 200
    info = sf.info(io.BytesIO(r.content))
    assert info.duration == pytest.approx(0.4 + 16 * BAR, abs=0.05)


def test_import_keeps_the_lead_in_in_a_bar_of_its_own(ctx):
    client, _ = ctx
    song, take, _ = do_import(client, record(), bpm=BPM, first=0.4)
    assert take["kind"] == "song" and take["engine"] == "import"
    assert take["bars"] == 17 and take["bpm"] == BPM
    assert song["brief"]["bpm"] == BPM
    assert set(take["lanes"]) == {"drums", "music", "lead"}
    drums, sr = read_take(client, song["id"], take, "drums")
    assert len(drums) == int(round(17 * BAR * sr))
    # the first downbeat starts bar 2
    at = int(round(BAR * sr))
    before = np.abs(drums[at - int(0.3 * sr) : at - int(0.05 * sr)]).max()
    after = np.abs(drums[at : at + int(0.05 * sr)]).max()
    assert after > 0.2 and after > 4 * before
    assert any("bar 2" in n for n in take["analysis"]["notes"])


def test_the_vocals_go_to_the_lead_lane_and_the_lanes_add_up(ctx):
    client, separator = ctx
    song, take, _ = do_import(client, record(), bpm=BPM, first=0.4)
    assert separator.calls == 1
    lead, sr = read_take(client, song["id"], take, "lead")
    bar = int(round(BAR * sr))
    quiet = np.sqrt(np.mean(lead[2 * bar : 4 * bar] ** 2))
    loud = np.sqrt(np.mean(lead[6 * bar : 12 * bar] ** 2))
    assert loud > 10 * quiet
    mix, _ = sf.read(client.app.state.store.resolve_file(song["id"], take["file"]), always_2d=True)
    total = sum(read_take(client, song["id"], take, x)[0] for x in take["lanes"])
    assert np.sqrt(np.mean((mix - total) ** 2)) < 0.01
    assert take["analysis"]["import"]["vocals"] is True
    assert take["analysis"]["import"]["separation"] == "roformer"
    assert song["brief"]["vocals"]["layers"] == ["lead", "adlibs"]


def test_sections_cover_the_song_and_arrange_gets_the_same_ones(ctx):
    client, _ = ctx
    song, take, _ = do_import(client, record(), bpm=BPM, first=0.4)
    assert sum(s["bars"] for s in take["sections"]) == 17
    arr = song["arrangement"]["sections"]
    assert [s["id"] for s in arr] == [s["id"] for s in take["sections"]]
    assert [s["bars"] for s in arr] == [s["bars"] for s in take["sections"]]
    assert client.get(f"/api/projects/{song['id']}/takes/{take['id']}/audio").status_code == 200


def test_a_tempo_off_a_whole_bpm_is_stretched(ctx):
    client, _ = ctx
    song, take, _ = do_import(client, record(bpm=91.4, start=0.0), bpm=91.4, first=0.0)
    assert take["bpm"] == 91 and take["bars"] == 16
    assert take["analysis"]["import"]["stretch"] == pytest.approx(91 / 91.4, abs=1e-4)
    assert any("stretched" in n for n in take["analysis"]["notes"])


def test_a_song_without_singing_stays_on_the_beat_lanes(ctx):
    client, _ = ctx
    song, take, _ = do_import(client, record(vocals=False), bpm=BPM, first=0.4)
    assert set(take["lanes"]) == {"drums", "music"}
    assert song["brief"]["vocals"]["layers"] == []
    assert any("no clear singing" in n for n in take["analysis"]["notes"])


def test_import_works_without_a_separator(settings, ace_engine, comfy_engine):
    settings = __import__("dataclasses").replace(settings, acestep_base_model=None)
    with build(settings, ace_engine, comfy_engine, None) as client:
        assert client.get("/api/meta").json()["separation"]["ready"] is False
        _, take, _ = do_import(client, record(), bpm=BPM, first=0.4)
        assert set(take["lanes"]) == {"drums", "music"}
        assert any("not separated" in n for n in take["analysis"]["notes"])


def test_a_failing_separator_does_not_fail_the_import(settings, ace_engine, comfy_engine):
    with build(settings, ace_engine, comfy_engine, FakeSeparator(fail="out of memory")) as client:
        _, take, _ = do_import(client, record(), bpm=BPM, first=0.4)
        assert set(take["lanes"]) == {"drums", "music"}
        assert any("out of memory" in n for n in take["analysis"]["notes"])


def test_an_imported_song_rearranges_and_takes_adlibs(ctx):
    client, _ = ctx
    song, take, _ = do_import(client, record(), bpm=BPM, first=0.4)
    sid = song["id"]
    r = client.put(
        f"/api/projects/{sid}/takes/{take['id']}/sections",
        json={"sections": [{"kind": "intro", "bars": 5}, {"kind": "verse", "bars": 8},
                           {"kind": "outro", "bars": 4}]},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/rearrange",
        json={"order": [0, 2, 1], "smooth": False},
    )
    assert r.status_code == 202, r.text
    moved = wait_ok(client, sid)["takes"][-1]
    assert moved["status"] == "ok", moved["error"]
    assert [s["kind"] for s in moved["sections"]] == ["intro", "outro", "verse"]
    assert "lead" in moved["lanes"]
    r = client.post(
        f"/api/projects/{sid}/takes/{moved['id']}/vocals",
        json={"preset": "more_adlibs", "start_bar": 10, "end_bar": 17},
    )
    assert r.status_code == 202, r.text
    sung = wait_ok(client, sid)["takes"][-1]
    assert sung["status"] == "ok", sung["error"]
    assert "adlibs" in sung["lanes"]


def test_a_song_is_imported_once_and_a_bad_file_leaves_nothing(ctx):
    client, _ = ctx
    song, take, found = do_import(client, record(), bpm=BPM, first=0.4)
    r = client.post(
        f"/api/projects/{song['id']}/import",
        json={"file": song["import_file"], "bpm": BPM, "first_beat_s": 0.4},
    )
    assert r.status_code == 409
    before = len(client.get("/api/projects").json())
    r = client.post(
        "/api/imports",
        files={"file": ("junk.wav", b"not audio", "audio/wav")},
        data={"subgenre": "trap"},
    )
    assert r.status_code == 409
    assert len(client.get("/api/projects").json()) == before


def test_the_grid_keeps_to_the_bar_cap():
    audio = np.zeros((SR * 420, 2), dtype="float32") + 0.1
    with pytest.raises(ProjectError, match="up to 256 bars"):
        plan_grid(audio, 160, 0.0)
    with pytest.raises(ProjectError, match="too short"):
        plan_grid(audio[: SR * 3], 90, 0.0)


def test_a_short_lead_in_is_cut_off():
    audio = beat_track(BPM)
    grid, notes = plan_grid(lead_in(audio, 0.03), BPM, 0.03)
    assert grid.lead_bars == 0 and grid.bars == 16 and not notes
    out = grid.apply(lead_in(audio, 0.03))
    assert np.allclose(out[:SR], audio[:SR], atol=1e-4)


def test_the_guess_puts_lines_where_the_song_changes():
    mix = beat_track(BPM, plan="aaaabbbbbbbbaaaabbbbbbbb", bars_each=1)
    sections = guess_sections(mix, SR, 24)
    assert sum(s["bars"] for s in sections) == 24
    starts = np.cumsum([0, *(s["bars"] for s in sections)])[1:-1]
    assert all(x % 4 == 0 for x in starts)
    assert {4, 12, 16} <= set(starts.tolist())
    # the two long blocks sound alike, and they get the same kind
    assert sections[1]["kind"] == sections[-1]["kind"] or sections[-1]["kind"] == "outro"


def test_long_sections_are_split():
    sections = guess_sections(beat_track(BPM, plan="a" * 48, bars_each=1), SR, 48)
    assert sum(s["bars"] for s in sections) == 48
    assert max(s["bars"] for s in sections) <= 32
