import dataclasses

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.arrangement import Arrangement, template
from hiphop_studio.draft import draft_lyrics, fit_vocal, lead_lyrics, split_draft
from hiphop_studio.engines import AceStepEngine, MiniMaxEngine
from hiphop_studio.engines.base import EngineError, UnsupportedJob
from hiphop_studio.jobs import JobSpec, JobType

from .fakes import make_acestep_app, make_minimax_app
from .synth import beat
from .test_arrangement_api import wait_ok
from .test_sketch_api import FakeProcess
from .test_studio_api import read_take

SR = 44100


def spec(**kw):
    kw = {"lyrics": "[Inst]", "duration_s": 60, **kw}
    return JobSpec(JobType.GENERATE, prompt="dark trap, 140 BPM, F minor", **kw)


def engine(settings, **app_kw):
    app = make_minimax_app(**app_kw)
    return MiniMaxEngine(settings, http=TestClient(app)), app


# -- the engine ---------------------------------------------------------------------------------------
def test_the_engine_sends_what_the_api_reference_asks_for(minimax_settings, tmp_path):
    eng, app = engine(minimax_settings)
    out = eng.run(spec(extra={"instrumental": True}), tmp_path)
    body = app.state.fake["bodies"][0]
    assert body["model"] == "music-3.0" and body["is_instrumental"] is True and "lyrics" not in body
    assert body["output_format"] == "hex" and body["audio_setting"]["format"] == "mp3"
    assert app.state.fake["auth"] == ["Bearer test-key"]
    assert out.outputs[0].suffix == ".mp3" and sf.info(str(out.outputs[0])).duration > 5
    assert "test-key" not in str(out.submitted)  # the key never lands in a report

    sung = engine(minimax_settings)[0]
    sung.run(spec(lyrics="[Verse]\nline one"), tmp_path)
    assert sung.http.app.state.fake["bodies"][0]["lyrics"] == "[Verse]\nline one"


def test_the_engine_turns_error_codes_into_plain_words(minimax_settings, tmp_path):
    for code, words in (
        (1008, "balance"),
        (1026, "flagged"),
        (1002, "too many"),
        (2013, "refused"),
    ):
        eng, _ = engine(minimax_settings, error_code=code)
        with pytest.raises(EngineError, match=words):
            eng.run(spec(), tmp_path)
    wrong = MiniMaxEngine(
        dataclasses.replace(minimax_settings, minimax_api_key="other"),
        http=TestClient(make_minimax_app()),
    )
    with pytest.raises(EngineError, match="API key"):
        wrong.run(spec(), tmp_path)


def test_the_engine_refuses_other_jobs_and_a_missing_key(settings, minimax_settings, tmp_path):
    eng, _ = engine(minimax_settings)
    assert eng.supports(JobType.GENERATE) == (True, "")
    assert (
        eng.supports(JobType.REPAINT)[0] is False and "ACE-Step" in eng.supports(JobType.REPAINT)[1]
    )
    keyless = MiniMaxEngine(settings, http=TestClient(make_minimax_app()))
    assert keyless.supports(JobType.GENERATE)[0] is False
    with pytest.raises(UnsupportedJob, match="HHS_MINIMAX_API_KEY"):
        keyless.run(spec(), tmp_path)


def test_the_engine_survives_a_half_finished_or_empty_answer(minimax_settings, tmp_path):
    class Fake:
        def __init__(self, payload):
            self.payload = payload

        def post(self, *a, **k):
            import httpx

            return httpx.Response(200, json=self.payload)

    for payload, words in (
        ({"data": {"status": 1}, "base_resp": {"status_code": 0}}, "not finished"),
        ({"data": {"status": 2}, "base_resp": {"status_code": 0}}, "no audio"),
        ({"data": {"status": 2, "audio": "zz"}, "base_resp": {"status_code": 0}}, "decoded"),
    ):
        eng = MiniMaxEngine(minimax_settings, http=Fake(payload))
        with pytest.raises(EngineError, match=words):
            eng.run(spec(), tmp_path)


# -- lyrics ---------------------------------------------------------------------------------------------
def sung_arrangement() -> Arrangement:
    a = template("short_32")
    verse1, hook = a.sections[1], a.sections[2]
    verse1.vocals.lead.on, verse1.vocals.lead.lyrics = True, "first line\nsecond line"
    hook.vocals.lead.on, hook.vocals.lead.lyrics = True, "hook words"
    a.sections[3].vocals.lead.on = True
    a.sections[3].vocals.lead.same_as = verse1.id
    return a


def test_lyrics_get_section_tags_and_instrumental_sections_stay_instrumental():
    text, instrumental = draft_lyrics(sung_arrangement())
    assert not instrumental
    assert text.split("\n\n") == [
        "[Inst]",
        "[Verse]\nfirst line\nsecond line",
        "[Chorus]\nhook words",
        "[Verse]\nfirst line\nsecond line",  # same as the first verse
        "[Inst]",
    ]
    assert draft_lyrics(template("short_32")) == ("\n\n".join(["[Inst]"] * 5), True)
    a = sung_arrangement()
    assert lead_lyrics(a, a.sections[3]) == "first line\nsecond line"
    a.sections[1].vocals.lead.on = False  # a layer that is off sings nothing, even when copied
    assert lead_lyrics(a, a.sections[3]) == ""


# -- the split --------------------------------------------------------------------------------------------
def voices(n):
    """Two voices as band-limited noise with a slow envelope: broadband like a real voice, so the
    delay between a stem and the mix has one clear answer."""
    from scipy import signal

    t = np.arange(n) / SR
    rng = np.random.default_rng(5)

    def band(lo, hi):
        sos = signal.butter(4, [lo, hi], btype="band", fs=SR, output="sos")
        x = signal.sosfilt(sos, rng.standard_normal(n))
        return x / np.abs(x).max()

    lead = 0.25 * (0.5 * (1 + np.sin(2 * np.pi * 1.37 * t))) ** 2 * band(1800, 2400)
    back = 0.2 * (0.5 * (1 + np.sin(2 * np.pi * 0.61 * t))) ** 2 * band(2450, 2800)
    st = lambda x: np.stack([x, x], axis=1).astype("float32")  # noqa: E731
    return st(lead), st(back)


def test_the_vocal_fit_finds_the_delay_and_the_level():
    mix_beat = beat(140, 8, sr=SR)
    lead, back = voices(len(mix_beat))
    mix = mix_beat + lead + back
    delay = int(0.012 * SR)
    stem = np.zeros_like(lead)
    stem[delay:] = 0.8 * (lead + back)[:-delay]  # a stem that is 12 ms late and 20% too quiet
    fit = fit_vocal(mix, stem, SR)
    assert fit["lag"] == pytest.approx(-delay, abs=4) and fit["gain"] == pytest.approx(
        1.25, rel=0.12
    )
    assert fit["fit_pct"] > 5
    unrelated = np.random.default_rng(3).standard_normal(stem.shape).astype("float32") * 0.1
    assert fit_vocal(mix, unrelated, SR)["fit_pct"] < 1


def test_the_lanes_sum_back_to_the_draft_and_a_bad_stem_is_called_out():
    mix_beat = beat(140, 8, sr=SR)
    lead, back = voices(len(mix_beat))
    mix = mix_beat + lead + back
    parts, report = split_draft(mix, SR, lead + back, back)
    assert set(parts) == {"drums", "music", "lead", "adlibs"}
    assert report["leftover_pct"] < 0.5 and report["vocal_fit_pct"] > 5 and report["warnings"] == []
    assert np.abs(sum(parts.values()) - mix).max() < 1e-3
    assert np.abs(parts["lead"] - lead).max() < 0.05 and np.abs(parts["adlibs"] - back).max() < 0.05

    # the vocal is out of the beat lanes: far less 2 kHz left in them than in the draft
    def tone(x, f):
        spec_ = np.abs(np.fft.rfft(x[:, 0]))
        return spec_[int(f * len(x) / SR)]

    assert tone(parts["music"] + parts["drums"], 2100) < 0.2 * tone(mix, 2100)

    junk = np.random.default_rng(4).standard_normal(mix.shape).astype("float32") * 0.1
    _, bad = split_draft(mix, SR, junk, junk * 0.5)
    assert bad["vocal_fit_pct"] < 3 and "probably wrong" in bad["warnings"][0]

    plain, report = split_draft(mix, SR, None, None)
    assert set(plain) == {"drums", "music"} and report["method"] == "hpss"


# -- the whole flow ---------------------------------------------------------------------------------------------
def make_ctx(minimax_settings, ace_engine_settings=None, **mm_kw):
    mm = make_minimax_app(**mm_kw)
    ace = make_acestep_app(band_stems=True)
    s = ace_engine_settings or minimax_settings
    app = create_app(
        s,
        {
            "acestep-api": AceStepEngine(s, http=TestClient(ace), poll_s=0.0),
            "minimax-api": MiniMaxEngine(s, http=TestClient(mm)),
        },
        processes={"acestep-api": FakeProcess()},
        web_dir=s.data_dir / "no-web",
    )
    return app, mm, ace


def new_draft_song(client, arrangement=None, **brief):
    song = client.post("/api/projects", json={"title": "Draft", "subgenre": "trap"}).json()
    sid = song["id"]
    put = client.put(
        f"/api/projects/{sid}/brief", json={**song["brief"], "engine": "minimax", **brief}
    )
    assert put.status_code == 200, put.text
    arr = (arrangement or template("short_32")).model_dump()
    assert client.put(f"/api/projects/{sid}/arrangement", json=arr).status_code == 200
    return sid


def test_an_instrumental_draft_opens_as_drums_and_music_lanes(minimax_settings):
    app, mm, ace = make_ctx(minimax_settings)
    with TestClient(app) as client:
        sid = new_draft_song(client)
        r = client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        assert r.status_code == 202, r.text
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "ok", take["error"]
        assert take["engine"] == "minimax-api" and take["kind"] == "song" and take["bars"] == 32
        assert set(take["lanes"]) == {"drums", "music"} and take["split"]["method"] == "hpss"
        body = mm.state.fake["bodies"][0]
        assert (
            body["is_instrumental"] is True
            and "140 BPM" in body["prompt"]
            and "F minor" in body["prompt"]
        )
        assert (
            ace.state.fake["submitted"] == []
        )  # ACE-Step was not needed for an instrumental draft
        drums, sr = read_take(client, sid, take, "drums")
        assert len(drums) == round(32 * 240 / 140 * sr)  # grid-locked to the arrangement
        assert take["analysis"]["draft_notes"] == []
        assert take["analysis"]["key_check"]["lane"] == "music"


def test_a_sung_draft_splits_into_lead_and_ad_libs_that_sum_to_the_mix(minimax_settings):
    app, mm, ace = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        assert (
            client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1}).status_code == 202
        )
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "ok", take["error"]
        assert set(take["lanes"]) == {"drums", "music", "lead", "adlibs"}
        body = mm.state.fake["bodies"][0]
        assert "is_instrumental" not in body and body["lyrics"].count("[Inst]") == 2
        tracks = [
            f["track_name"] for f in ace.state.fake["submitted"] if f.get("task_type") == "extract"
        ]
        assert tracks == ["vocals", "backing_vocals"]
        split = take["split"]
        assert (
            split["vocal_fit_pct"] >= 5 and split["warnings"] == [] and split["leftover_pct"] < 1.0
        )
        lanes = {k: read_take(client, sid, take, k)[0] for k in take["lanes"]}
        mix, _ = sf.read(client.app.state.store.resolve_file(sid, take["file"]), always_2d=True)
        n = min(len(mix), *(len(v) for v in lanes.values()))
        total = sum(v[:n] for v in lanes.values())
        assert np.abs(np.clip(total, -1.0, 1.0) - mix[:n]).max() < 5e-3  # the mix file is clipped
        assert np.abs(lanes["lead"]).max() > 0.02 and np.abs(lanes["adlibs"]).max() > 0.02

        # the editable lanes work with the rest of the app: levels, render, stems
        got = client.get(f"/api/projects/{sid}/takes/{take['id']}/stems")
        assert got.status_code == 200 and len(got.content) > 1000


def test_a_draft_that_does_not_fit_the_arrangement_says_so(minimax_settings):
    app, _, _ = make_ctx(minimax_settings, bars=40)
    with TestClient(app) as client:
        sid = new_draft_song(client)
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "ok"
        notes = take["analysis"]["draft_notes"]
        assert any("trimmed" in n and "32" in n for n in notes), notes


def test_a_draft_is_refused_with_a_reason_when_it_cannot_run(settings, minimax_settings):
    # no key
    app, _, _ = make_ctx(settings)
    with TestClient(app) as client:
        sid = new_draft_song(client)
        r = client.post(f"/api/projects/{sid}/generate-song", json={})
        assert r.status_code == 409 and "HHS_MINIMAX_API_KEY" in r.json()["detail"]
    # sample mode is ACE-Step only
    app, _, _ = make_ctx(minimax_settings)
    with TestClient(app) as client:
        sid = new_draft_song(client)

        def sample(s):
            s.brief.sample.mode, s.brief.sample.description = "generate", "soul loop"

        client.app.state.store.update(sid, sample)
        r = client.post(f"/api/projects/{sid}/generate-song", json={})
        assert r.status_code == 409 and "ACE-Step only" in r.json()["detail"]
    # a sung draft needs the base model to split the vocals
    no_base = dataclasses.replace(minimax_settings, acestep_base_model=None)
    app, mm, _ = make_ctx(no_base)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead"]})
        r = client.post(f"/api/projects/{sid}/generate-song", json={})
        assert r.status_code == 409 and "base model" in r.json()["detail"]
        assert mm.state.fake["bodies"] == []  # nothing was sent, nothing was paid for


def test_a_failing_draft_marks_the_take_failed_with_minimaxs_reason(minimax_settings):
    app, _, _ = make_ctx(minimax_settings, error_code=1008)
    with TestClient(app) as client:
        sid = new_draft_song(client)
        client.post(f"/api/projects/{sid}/generate-song", json={})
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "failed" and "balance" in take["error"]


def test_sketches_stay_on_ace_step_even_when_the_brief_says_minimax(minimax_settings):
    app, mm, ace = make_ctx(minimax_settings)
    with TestClient(app) as client:
        sid = new_draft_song(client)
        r = client.post(f"/api/projects/{sid}/generate", json={"takes": 1})
        assert r.status_code == 202, r.text
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "ok" and take["engine"] == "acestep-api"
        assert mm.state.fake["bodies"] == []


def test_meta_says_whether_minimax_is_ready(settings, minimax_settings):
    for s, ready in ((settings, False), (minimax_settings, True)):
        app, _, _ = make_ctx(s)
        with TestClient(app) as client:
            m = client.get("/api/meta").json()
            assert m["features"]["minimax"] is True and m["release"] == "R6"
            assert m["minimax"]["ready"] is ready and m["minimax"]["model"] == "music-3.0"


def test_backing_moves_from_ad_libs_to_vocalisms_bar_by_bar_without_ai(minimax_settings):
    app, _, ace = make_ctx(minimax_settings, vocals=True)
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        base = wait_ok(client, sid)["takes"][0]
        ace_jobs = len(ace.state.fake["submitted"])
        r = client.post(
            f"/api/projects/{sid}/takes/{base['id']}/vocals/move",
            json={"from_lane": "adlibs", "to_lane": "vocalisms", "start_bar": 5, "end_bar": 12},
        )
        assert r.status_code == 201, r.text
        take = next(
            t
            for t in client.get(f"/api/projects/{sid}").json()["takes"]
            if t["parent"] == base["id"]
        )
        assert take["status"] == "ok" and take["edit"]["kind"] == "move"
        assert set(take["lanes"]) >= {"adlibs", "vocalisms", "lead"}
        assert len(ace.state.fake["submitted"]) == ace_jobs  # no engine job
        ad0, sr = read_take(client, sid, base, "adlibs")
        ad1, _ = read_take(client, sid, take, "adlibs")
        vo1, _ = read_take(client, sid, take, "vocalisms")
        s, e = round(4 * 240 / 140 * sr), round(12 * 240 / 140 * sr)
        half = int(sr * 0.03)
        assert np.abs(ad1[s + half : e - half]).max() < 1e-4  # gone from Ad-libs in those bars
        assert np.abs(vo1[s + half : e - half]).max() > 0.01  # and now on Vocalisms
        assert np.abs(vo1[: s - half]).max() < 1e-4 and np.abs(vo1[e + half :]).max() < 1e-4
        assert np.array_equal(ad1[: s - half], ad0[: s - half])  # the rest of Ad-libs is untouched
        # what was moved is what was there: the two lanes together are the old Ad-libs
        assert np.abs((ad1 + vo1)[s + half : e - half] - ad0[s + half : e - half]).max() < 1e-4
        bad = client.post(
            f"/api/projects/{sid}/takes/{base['id']}/vocals/move",
            json={"from_lane": "adlibs", "to_lane": "adlibs", "start_bar": 5, "end_bar": 6},
        )
        assert bad.status_code == 409


def test_a_split_that_does_not_match_the_draft_is_flagged_in_the_take(minimax_settings):
    mm = make_minimax_app(vocals=True)
    ace = make_acestep_app()  # its extract returns a stem unrelated to the draft
    app = create_app(
        minimax_settings,
        {
            "acestep-api": AceStepEngine(minimax_settings, http=TestClient(ace), poll_s=0.0),
            "minimax-api": MiniMaxEngine(minimax_settings, http=TestClient(mm)),
        },
        processes={"acestep-api": FakeProcess()},
        web_dir=minimax_settings.data_dir / "no-web",
    )
    with TestClient(app) as client:
        sid = new_draft_song(client, sung_arrangement(), vocals={"layers": ["lead", "adlibs"]})
        client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
        take = wait_ok(client, sid)["takes"][0]
        assert take["status"] == "ok"
        assert take["split"]["vocal_fit_pct"] < 3
        assert "probably wrong" in take["split"]["warnings"][0]
        assert take["split"]["leftover_pct"] < 1.0  # the lanes still sum to the draft
