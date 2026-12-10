import numpy as np
import soundfile as sf

from hiphop_studio.audio_checks import analyze, findings, same_audio
from hiphop_studio.metrics import VramSampler, gpu_info, read_vram_used_mib


class Done:
    def __init__(self, out="", code=0):
        self.stdout, self.returncode = out, code


def test_vram_reader_parses_and_handles_failure():
    assert read_vram_used_mib(0, lambda *a, **k: Done("4321\n")) == 4321
    assert read_vram_used_mib(0, lambda *a, **k: Done("", 9)) is None

    def boom(*a, **k):
        raise FileNotFoundError

    assert read_vram_used_mib(0, boom) is None
    assert gpu_info(0, boom) == {}


def test_gpu_info_parses():
    info = gpu_info(0, lambda *a, **k: Done("NVIDIA GeForce RTX 4070 Ti, 12282, 560.94\n"))
    assert info["name"].endswith("4070 Ti") and info["memory_total_mib"] == 12282


def test_sampler_tracks_baseline_and_peak():
    values = iter([1000, 1000, 5000, 9000, 3000])
    last = {"v": 3000}

    def read():
        last["v"] = next(values, last["v"])
        return last["v"]

    with VramSampler(read, interval=0.01) as s:
        import time

        time.sleep(0.15)
    assert s.baseline == 1000 and s.peak == 9000


def test_sampler_without_gpu():
    with VramSampler(lambda: None, 0.01) as s:
        pass
    assert s.baseline is None and s.peak is None


def write(path, data, sr=22050):
    sf.write(path, data, sr)


def test_analyze_and_findings(tmp_path):
    t = np.arange(22050 * 2) / 22050
    tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype("float32")
    a, silent, clip = tmp_path / "a.wav", tmp_path / "s.wav", tmp_path / "c.wav"
    write(a, tone)
    write(silent, np.zeros_like(tone))
    write(clip, np.clip(tone * 10, -1, 1))
    st = analyze(a)
    assert abs(st.duration_s - 2.0) < 0.01
    assert findings(st, 2.0) == []
    assert any("silent" in n for n in findings(analyze(silent), 2.0))
    assert any("clip" in n for n in findings(analyze(clip), 2.0))
    assert any("duration" in n for n in findings(st, 10.0))
    assert same_audio(a, a) and not same_audio(a, clip)
