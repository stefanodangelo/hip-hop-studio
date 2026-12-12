import pytest
from fastapi.testclient import TestClient

from hiphop_studio.audio_checks import analyze
from hiphop_studio.engines import (
    ComfyClient,
    ComfyEngine,
    ComfyError,
    ComfyValidationError,
    UnsupportedJob,
)
from hiphop_studio.jobs import JobSpec, JobType

from .fakes import make_comfy_app


def gen(**kw):
    return JobSpec(JobType.GENERATE, prompt="dark trap", duration_s=12, bpm=140, seed=3, **kw)


def test_generate_runs_and_downloads(comfy_engine, comfy_app, tmp_path):
    out = comfy_engine.run(gen(), tmp_path / "out")
    assert len(out.outputs) == 1
    assert analyze(out.outputs[0]).duration_s == pytest.approx(12, abs=0.1)
    graph = comfy_app.state.fake["prompts"][0]
    enc = graph["3"]["inputs"]
    assert enc["tags"] == "dark trap" and enc["seed"] == 3 and enc["bpm"] == 140
    assert enc["duration"] == 12 and graph["1"]["inputs"]["ckpt_name"].endswith(".safetensors")
    assert graph["8"]["inputs"]["filename_prefix"].startswith("hhs/")
    assert out.submitted["prompt_id"]


def test_supports_reports_missing_templates(comfy_engine):
    assert comfy_engine.supports(JobType.GENERATE) == (True, "")
    ok, why = comfy_engine.supports(JobType.LEGO)
    assert not ok and "lego.json" in why
    with pytest.raises(UnsupportedJob):
        comfy_engine.run(
            JobSpec(JobType.LEGO, track="drums", model="base", source_audio=__file__),
            __import__("pathlib").Path("."),
        )


def test_base_model_without_checkpoint_is_unsupported(comfy_engine, tmp_path):
    with pytest.raises(UnsupportedJob, match="BASE_CHECKPOINT"):
        comfy_engine.params_for(gen(model="base"), "j", None)


def test_validation_error_is_readable(settings, tmp_path):
    app = make_comfy_app()
    engine = ComfyEngine(ComfyClient("http://t", http=TestClient(app), poll_s=0), settings)
    broken = tmp_path / "wf"
    (broken / "comfy").mkdir(parents=True)
    (broken / "comfy" / "generate.json").write_text(
        '{"1": {"class_type": "Missing", "inputs": {}}}'
    )
    import dataclasses

    engine.settings = dataclasses.replace(settings, workflows_dir=broken)
    with pytest.raises(ComfyValidationError, match="node 1 \\[Missing\\]"):
        engine.run(gen(), tmp_path / "o")


def test_execution_error_surfaces_node_and_message(settings, tmp_path):
    engine = ComfyEngine(
        ComfyClient("http://t", http=TestClient(make_comfy_app(fail_node="6")), poll_s=0), settings
    )
    with pytest.raises(ComfyError, match="node 6 .*CUDA out of memory"):
        engine.run(gen(), tmp_path / "o")


def test_upload_and_free(comfy_engine, comfy_app, tmp_path):
    f = tmp_path / "beat.wav"
    f.write_bytes(b"abc")
    assert comfy_engine.client.upload_audio(f) == "beat.wav"
    assert comfy_app.state.fake["inputs"]["beat.wav"] == b"abc"
    comfy_engine.release_memory()
    assert comfy_app.state.fake["freed"] == 1


def test_preflight_lints_shipped_template(comfy_engine):
    report = comfy_engine.preflight()
    assert report == {"generate.json": [], "repaint.json": []}


def test_describe(comfy_engine):
    d = comfy_engine.describe()
    assert d["devices"][0]["vram_total_mib"] == 12288
