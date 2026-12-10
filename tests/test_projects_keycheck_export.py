import json
import shutil

import numpy as np
import pytest
import soundfile as sf

from hiphop_studio.brief import Brief
from hiphop_studio.export import ExportUnavailable, export_take
from hiphop_studio.keycheck import (
    chromagram,
    compare_to_brief,
    estimate_from_chroma,
    relative_major,
)
from hiphop_studio.projects import NotFound, ProjectError, ProjectStore, Song, Take, slugify

SR = 44100


def _note(midi, dur):
    f = 440 * 2 ** ((midi - 69) / 12)
    t = np.arange(int(SR * dur)) / SR
    return sum(0.2 / k * np.sin(2 * np.pi * f * k * t) for k in (1, 2, 3, 4))


def _progression(chords):
    return np.concatenate([sum(_note(m, 2.0) for m in c) for c in chords])


A_MINOR = [[45, 57, 60, 64], [50, 62, 65, 69], [45, 57, 60, 64], [52, 64, 68, 71]]
C_MAJOR = [[48, 60, 64, 67], [53, 65, 69, 72], [55, 67, 71, 74], [48, 60, 64, 67]]


def test_keycheck_tells_minor_from_major():
    minor = estimate_from_chroma(chromagram(_progression(A_MINOR), SR))
    major = estimate_from_chroma(chromagram(_progression(C_MAJOR), SR))
    assert (minor.root, minor.mode) == ("A", "minor") and minor.mode_margin > 0
    assert (major.root, major.mode) == ("C", "major") and major.mode_margin < 0


def test_keycheck_flags_relative_major_drift():
    major = estimate_from_chroma(chromagram(_progression(C_MAJOR), SR))
    drift = compare_to_brief(major, "A minor")
    assert drift["verdict"] == "drift" and "relative major" in drift["message"]
    ok = compare_to_brief(estimate_from_chroma(chromagram(_progression(A_MINOR), SR)), "A minor")
    assert ok["verdict"] == "ok"
    assert relative_major("A") == "C" and relative_major("F") == "G#"


def test_keycheck_handles_silence():
    est = estimate_from_chroma(chromagram(np.zeros(SR), SR))
    assert est.confidence == 0.0


def test_store_create_load_update(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    song = store.create("Dark Trap #1!", Brief())
    assert song.id.startswith("dark-trap-1-") and (store.folder(song.id) / "audio").is_dir()
    assert store.load(song.id).title == "Dark Trap #1!"
    store.update(song.id, lambda s: s.takes.append(Take(id="t00000001", number=1, seed=7)))
    again = store.load(song.id)
    assert again.takes[0].seed == 7 and again.updated_at >= song.updated_at
    raw = json.loads((store.folder(song.id) / "song.json").read_text())
    assert raw["format_version"] == 1 and raw["brief"]["subgenre"] == "trap"
    assert not (store.folder(song.id) / "song.json.tmp").exists()


def test_old_and_extra_fields_load(tmp_path):
    store = ProjectStore(tmp_path / "p")
    song = store.create("x", Brief())
    path = store.folder(song.id) / "song.json"
    raw = json.loads(path.read_text())
    raw["arrangement"] = {"from": "a later release"}
    del raw["takes"]
    path.write_text(json.dumps(raw))
    assert store.load(song.id).takes == []


def test_ids_cannot_escape(tmp_path):
    store = ProjectStore(tmp_path / "p")
    for bad in ("../x", "a/b", "", "A", ".hidden", "x" * 80):
        with pytest.raises(NotFound):
            store.load(bad)
    song = store.create("a", Brief())
    with pytest.raises(ProjectError):
        store.resolve_file(song.id, "../../etc/passwd")
    assert store.resolve_file(song.id, "audio/x.flac").parent.name == "audio"


def test_list_delete_and_damaged_song(tmp_path):
    store = ProjectStore(tmp_path / "p")
    a, b = store.create("a", Brief()), store.create("b", Brief())
    (store.root / "broken").mkdir()
    (store.root / "broken" / "song.json").write_text("{nope")
    assert {s.id for s in store.list()} == {a.id, b.id}
    store.delete(a.id)
    assert [s.id for s in store.list()] == [b.id]
    assert any((tmp_path / "trash").iterdir())
    with pytest.raises(NotFound):
        store.delete(a.id)


def test_recover_interrupted_takes(tmp_path):
    store = ProjectStore(tmp_path / "p")
    song = store.create("a", Brief())

    def add(s: Song) -> None:
        s.takes += [
            Take(id="t00000001", number=1, seed=1, status="running"),
            Take(id="t00000002", number=2, seed=2, status="ok"),
        ]

    store.update(song.id, add)
    assert store.recover_interrupted() == 1
    takes = store.load(song.id).takes
    assert takes[0].status == "failed" and "interrupted" in takes[0].error
    assert takes[1].status == "ok"


def test_slugify():
    assert slugify("Dark Trap #1!") == "dark-trap-1" and slugify("###") == "song"


@pytest.fixture
def flac(tmp_path):
    p = tmp_path / "src.flac"
    t = np.arange(SR) / SR
    sf.write(p, np.stack([0.3 * np.sin(2 * np.pi * 220 * t)] * 2, axis=1), SR)
    return p


def test_export_wav_flac(flac, tmp_path):
    wav = export_take(flac, "wav", tmp_path / "out", "song-take-1")
    assert sf.info(wav).format == "WAV" and sf.info(wav).subtype == "PCM_24"
    assert export_take(flac, "wav", tmp_path / "out", "song-take-1") == wav  # cached
    assert export_take(flac, "flac", tmp_path / "out", "song-take-1").suffix == ".flac"
    with pytest.raises(ValueError):
        export_take(flac, "ogg", tmp_path / "out", "x")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_export_mp3(flac, tmp_path):
    mp3 = export_take(flac, "mp3", tmp_path / "out", "s")
    assert mp3.stat().st_size > 1000


def test_export_mp3_without_ffmpeg(flac, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(ExportUnavailable, match="ffmpeg"):
        export_take(flac, "mp3", tmp_path / "out", "s")
