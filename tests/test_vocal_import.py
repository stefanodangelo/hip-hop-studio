import io

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from hiphop_studio.arrangement import template

from .songs import SR, beat_track, lead_in, voice, wav_bytes
from .test_arrangement_api import wait_ok
from .test_import import ctx, do_import  # noqa: F401 - ctx is a fixture
from .test_studio_api import read_take

BPM = 92
BAR = 240 / BPM


@pytest.fixture
def beat(ctx):  # noqa: F811
    """A 16-bar version with no vocals, and the WAV a rapper would have been sent."""
    client, separator = ctx
    record = wav_bytes(beat_track(BPM))
    song, take, _ = do_import(client, record, bpm=BPM, first=0.0)
    assert set(take["lanes"]) == {"drums", "music"} and take["bars"] == 16
    separator.calls = 0
    sent = client.get(f"/api/projects/{song['id']}/takes/{take['id']}/export?format=wav").content
    audio, sr = sf.read(io.BytesIO(sent), dtype="float32", always_2d=True)
    assert sr == SR
    return client, separator, song["id"], take, audio


def verse(n: int) -> np.ndarray:
    return voice(n, 4 * BAR, 12 * BAR)


def put(client, sid, audio, name="rapper.wav"):
    r = client.post(
        f"/api/projects/{sid}/assets?kind=song",
        files={"file": (name, wav_bytes(audio), "audio/wav")},
    )
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "song"
    return r.json()["name"]


def analyse(client, sid, take, asset, mode="song"):
    r = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/vocals/import/analyse",
        json={"asset": asset, "mode": mode},
    )
    assert r.status_code == 200, r.text
    return r.json()


def bring(client, sid, take, asset, found, **more):
    body = {
        "asset": asset,
        "mode": "song",
        "first_beat_s": found["first_beat_s"],
        "file_bpm": found["file_bpm"],
        "dst_bar": found["dst_bar"],
        **more,
    }
    r = client.post(f"/api/projects/{sid}/takes/{take['id']}/vocals/import", json=body)
    assert r.status_code == 202, r.text
    return wait_ok(client, sid)["takes"][-1]


def lag_ms(got: np.ndarray, want: np.ndarray) -> float:
    a, b = got[:, 0], want[:, 0]
    n = min(len(a), len(b))
    c = signal.correlate(a[:n], b[:n], mode="full", method="fft")
    lags = signal.correlation_lags(n, n, mode="full")
    near = np.abs(lags) < SR // 4
    return 1000 * lags[near][np.argmax(c[near])] / SR


def rms(x):
    return float(np.sqrt(np.mean(x**2))) if len(x) else 0.0


def bars(x, sr, first, last):
    a, b = int((first - 1) * BAR * sr), int(last * BAR * sr)
    return x[a:b]


def test_the_rappers_song_lands_where_it_was_recorded(beat):
    client, separator, sid, take, sent = beat
    name = put(client, sid, sent + verse(len(sent)))
    found = analyse(client, sid, take, name)
    assert found["status"] == "on_beat", found["message"]
    assert found["dst_bar"] == 1 and found["match_pct"] > 60
    assert "lines up at bar 1" in found["message"]

    new = bring(client, sid, take, name, found)
    assert new["status"] == "ok", new["error"]
    assert new["edit"]["kind"] == "import_vocals" and new["parent"] == take["id"]
    lead, sr = read_take(client, sid, new, "lead")
    assert lag_ms(lead, verse(len(sent))) == pytest.approx(0.0, abs=3.0)
    assert rms(bars(lead, sr, 6, 11)) > 10 * rms(bars(lead, sr, 1, 3))
    # the beat is untouched
    for lane in ("drums", "music"):
        old = read_take(client, sid, take, lane)[0]
        assert np.allclose(read_take(client, sid, new, lane)[0], old, atol=1e-5)
    assert separator.calls == 1


def test_a_count_in_before_the_beat_is_taken_off(beat):
    client, _, sid, take, sent = beat
    name = put(client, sid, lead_in(sent + verse(len(sent)), 2.0))
    found = analyse(client, sid, take, name)
    assert found["status"] == "on_beat"
    assert found["first_beat_s"] == pytest.approx(2.0, abs=0.002) and found["dst_bar"] == 1
    new = bring(client, sid, take, name, found)
    lead, _ = read_take(client, sid, new, "lead")
    assert lag_ms(lead, verse(len(sent))) == pytest.approx(0.0, abs=3.0)


def test_only_the_verse_on_adlibs_and_the_stems_are_cached(beat):
    client, separator, sid, take, sent = beat
    name = put(client, sid, sent + voice(len(sent), 0, 16 * BAR))
    found = analyse(client, sid, take, name)
    first = bring(client, sid, take, name, found, lane="adlibs", src_from=5, src_to=8,
                  src_bar=5, dst_bar=9)  # fmt: skip
    assert first["status"] == "ok", first["error"]
    adlibs, sr = read_take(client, sid, first, "adlibs")
    assert rms(bars(adlibs, sr, 9, 12)) > 0.02
    assert rms(bars(adlibs, sr, 1, 8)) < 1e-4 and rms(bars(adlibs, sr, 13, 16)) < 1e-4
    assert (first["edit"]["start_bar"], first["edit"]["end_bar"]) == (9, 12)

    again = bring(client, sid, first, name, found, lane="adlibs", src_from=5, src_to=8,
                  src_bar=5, dst_bar=9, replace=False)  # fmt: skip
    doubled, _ = read_take(client, sid, again, "adlibs")
    assert rms(bars(doubled, sr, 10, 11)) == pytest.approx(
        2 * rms(bars(adlibs, sr, 10, 11)), rel=0.02
    )
    assert separator.calls == 1  # the second placement used the cached stem

    client.delete(f"/api/projects/{sid}/takes/{again['id']}")  # undo
    left = client.get(f"/api/projects/{sid}").json()["takes"]
    assert [t["id"] for t in left][-1] == first["id"]


def test_dry_vocals_need_no_separator(beat):
    client, separator, sid, take, sent = beat
    name = put(client, sid, voice(int(4 * BAR * SR)), "acapella.wav")
    found = analyse(client, sid, take, name, mode="vocals")
    assert found["status"] == "vocals" and found["file_bpm"] == BPM and found["file_bars"] == 4
    new = bring(client, sid, take, name, found, mode="vocals", dst_bar=5, gain_db=-6)
    lead, sr = read_take(client, sid, new, "lead")
    assert rms(bars(lead, sr, 5, 8)) > 0.01 and rms(bars(lead, sr, 1, 4)) < 1e-4
    assert separator.calls == 0


def test_a_song_on_another_beat_is_stretched_to_fit(beat):
    client, _, sid, take, _ = beat
    other = beat_track(BPM * 0.95, plan="ddccbbaa", seed=11)
    name = put(client, sid, lead_in(other + voice(len(other), 0, None), 0.0), "other.wav")
    found = analyse(client, sid, take, name)
    assert found["status"] in ("tempo", "other"), found["message"]
    assert found["file_bpm"] == pytest.approx(BPM * 0.95, rel=0.01)
    new = bring(client, sid, take, name, found, dst_bar=1)
    assert new["status"] == "ok", new["error"]
    assert any("stretched" in n for n in new["edit"]["notes"])


def test_a_song_with_no_singing_says_so(beat):
    client, _, sid, take, sent = beat
    name = put(client, sid, sent)
    found = analyse(client, sid, take, name)
    new = bring(client, sid, take, name, found)
    assert new["status"] == "failed" and "no clear singing" in new["error"]


def test_vocals_go_on_vocal_lanes_only(beat):
    client, _, sid, take, sent = beat
    name = put(client, sid, sent)
    r = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/vocals/import",
        json={"asset": name, "file_bpm": BPM, "lane": "drums"},
    )
    assert r.status_code == 409
    r = client.post(
        f"/api/projects/{sid}/takes/{take['id']}/vocals/import",
        json={"asset": "missing.wav", "file_bpm": BPM},
    )
    assert r.status_code == 404


def test_a_song_made_here_matches_its_own_export(ctx):  # noqa: F811
    client, _ = ctx
    sid = client.post("/api/projects", json={"subgenre": "trap"}).json()["id"]
    client.put(f"/api/projects/{sid}/arrangement", json=template("short_32").model_dump())
    client.post(f"/api/projects/{sid}/generate-song", json={"takes": 1})
    take = wait_ok(client, sid)["takes"][-1]
    assert take["status"] == "ok", take["error"]
    sent = client.get(f"/api/projects/{sid}/takes/{take['id']}/export?format=wav").content
    audio, sr = sf.read(io.BytesIO(sent), dtype="float32", always_2d=True)
    audio = signal.resample_poly(audio, SR, sr, axis=0).astype("float32") if sr != SR else audio
    name = put(client, sid, audio + voice(len(audio), 10, 30))
    found = analyse(client, sid, take, name)
    assert found["status"] == "on_beat", found["message"]
    assert found["dst_bar"] == 1 and found["first_beat_s"] == pytest.approx(0.0, abs=0.002)
