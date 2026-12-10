import json

import pytest
from fastapi.testclient import TestClient

from hiphop_studio.audio_checks import analyze
from hiphop_studio.engines import AceStepEngine, EngineError, UnsupportedJob
from hiphop_studio.jobs import JobSpec, JobType

from .fakes import make_acestep_app, tone


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "src.flac"
    p.write_bytes(tone(20))
    return p


def test_generate_fields(ace_engine, ace_app, tmp_path):
    out = ace_engine.run(
        JobSpec(
            JobType.GENERATE,
            prompt="trap",
            lyrics="[inst]",
            duration_s=15,
            bpm=140,
            key="E minor",
            seed=9,
        ),
        tmp_path / "o",
    )
    f = ace_app.state.fake["submitted"][0]
    assert f["task_type"] == "text2music" and f["audio_duration"] == "15"
    assert f["bpm"] == "140" and f["key_scale"] == "E minor" and f["inference_steps"] == "8"
    assert f["use_random_seed"] == "false" and f["model"] == "acestep-v15-turbo"
    assert analyze(out.outputs[0]).duration_s == pytest.approx(15, abs=0.1)


def test_repaint_region_and_upload(ace_engine, ace_app, src, tmp_path):
    ace_engine.run(
        JobSpec(JobType.REPAINT, prompt="harder", source_audio=src, start_s=6.9, end_s=13.7),
        tmp_path / "o",
    )
    f = ace_app.state.fake["submitted"][0]
    assert f["task_type"] == "repaint" and f["repainting_start"] == "6.9"
    assert f["repainting_end"] == "13.7" and f["chunk_mask_mode"] == "explicit"


def test_lego_uses_base_model_and_configured_track_field(ace_engine, ace_app, src, tmp_path):
    ace_engine.run(
        JobSpec(JobType.LEGO, track="strings", model="base", source_audio=src), tmp_path / "o"
    )
    f = ace_app.state.fake["submitted"][0]
    assert f["task_type"] == "lego" and f["track_name"] == "strings"
    assert f["model"] == "acestep-v15-base" and f["inference_steps"] == "32"


def test_complete_sends_json_track_list(ace_engine, ace_app, src, tmp_path):
    ace_engine.run(
        JobSpec(JobType.COMPLETE, tracks=("bass", "strings"), model="base", source_audio=src),
        tmp_path / "o",
    )
    f = ace_app.state.fake["submitted"][0]
    assert json.loads(f["complete_track_classes"]) == ["bass", "strings"]


def test_base_without_model_name_is_unsupported(settings, src, tmp_path):
    import dataclasses

    s = dataclasses.replace(settings, acestep_base_model=None)
    engine = AceStepEngine(s, http=TestClient(make_acestep_app()), poll_s=0)
    with pytest.raises(UnsupportedJob, match="BASE_MODEL"):
        engine.run(
            JobSpec(JobType.EXTRACT, track="drums", model="base", source_audio=src), tmp_path / "o"
        )


def test_failed_task_surfaces_message(settings, src, tmp_path):
    engine = AceStepEngine(
        settings, http=TestClient(make_acestep_app(fail_labels=("lego/vocals",))), poll_s=0
    )
    with pytest.raises(EngineError, match="not supported"):
        engine.run(
            JobSpec(JobType.LEGO, track="vocals", model="base", source_audio=src), tmp_path / "o"
        )


def test_separate_not_supported_here(ace_engine):
    ok, why = ace_engine.supports(JobType.SEPARATE)
    assert not ok and "extract" in why


def test_models_and_describe(ace_engine):
    assert ace_engine.describe()["models"]["models"][0]["name"] == "acestep-v15-turbo"
