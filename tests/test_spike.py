import json

from hiphop_studio.jobs import JobResult, JobType
from hiphop_studio.spike import (
    Backend,
    default_jobs,
    recommend,
    render_markdown,
    run_spike,
    select_jobs,
)


def vram_counter():
    state = {"n": 0}

    def read():
        state["n"] += 1000
        return 2000 + state["n"] % 7000

    return read


def test_default_jobs_are_valid_shapes():
    jobs = default_jobs()
    labels = [j.display for j in jobs]
    assert labels[0] == "generate" and "lego/vocals" in labels and "complete" in labels
    repaint = next(j for j in jobs if j.type is JobType.REPAINT)
    assert repaint.start_s == 6.86 and repaint.end_s == 13.71  # bars 5-8 at 140 BPM


def test_select_jobs():
    jobs = default_jobs()
    assert {j.type for j in select_jobs(jobs, ["lego"])} == {JobType.LEGO}
    assert [j.display for j in select_jobs(jobs, ["generate", "extract/drums"])] == [
        "generate",
        "extract/drums",
    ]
    assert select_jobs(jobs, None) == jobs


def test_full_spike_on_fakes(comfy_engine, ace_engine, tmp_path):
    report = run_spike(
        [Backend(comfy_engine), Backend(ace_engine)],
        default_jobs(duration_s=12),
        tmp_path / "run",
        vram_counter(),
        gpu={"name": "fake", "memory_total_mib": 12282},
        interval=0.01,
        log=lambda m: None,
    )
    by = {(r.backend, r.label): r for r in report.results}
    assert by[("comfyui", "generate")].status == "ok"
    assert by[("comfyui", "repaint")].status == "ok"
    assert by[("comfyui", "cover")].status == "skipped"  # no template shipped
    for label in (
        "generate",
        "repaint",
        "cover",
        "extract/drums",
        "lego/strings",
        "lego/backing_vocals",
        "lego/vocals",
        "complete",
    ):
        assert by[("acestep-api", label)].status == "ok", label
    assert by[("acestep-api", "separate")].status == "skipped"
    assert by[("acestep-api", "generate")].peak_vram_mib is not None
    text = "\n".join(report.decisions)
    assert "ENGINE: only the ACE-Step API server" in text
    assert "VOCAL LAYERS: lead and ad-libs can be generated" in text
    assert "COMPLETE: runs via acestep-api" in text
    assert "ACE-Step's extract task works as a stopgap" in text
    json_path, md_path = report.write(tmp_path / "run")
    assert json.loads(json_path.read_text())["decisions"]
    md = md_path.read_text()
    assert "Listening checklist" in md and "lego/vocals" in md and "| acestep-api |" in md


def test_chain_uses_generated_audio_as_source(comfy_engine, ace_engine, ace_app, tmp_path):
    run_spike(
        [Backend(ace_engine)],
        select_jobs(default_jobs(duration_s=12), ["generate", "cover"]),
        tmp_path,
        lambda: None,
        log=lambda m: None,
    )
    assert [f["task_type"] for f in ace_app.state.fake["submitted"]] == ["text2music", "cover"]


def test_job_without_source_is_skipped(ace_engine, tmp_path):
    report = run_spike(
        [Backend(ace_engine)],
        select_jobs(default_jobs(), ["cover"]),
        tmp_path,
        lambda: None,
        log=lambda m: None,
    )
    assert report.results[0].status == "skipped" and "no source" in report.results[0].error


def test_engine_start_failure_is_reported(ace_engine, tmp_path):
    class Dead:
        def start(self):
            raise RuntimeError("port in use")

        def stop(self):
            pass

    report = run_spike(
        [Backend(ace_engine, Dead())],
        select_jobs(default_jobs(), ["generate"]),
        tmp_path,
        lambda: None,
        log=lambda m: None,
    )
    assert report.results[0].status == "failed" and "port in use" in report.results[0].error


def mk(backend, label, status="ok", peak=None):
    return JobResult(JobType.GENERATE, backend, label, status, peak_vram_mib=peak)


def test_recommend_comfy_only_and_fallbacks():
    core = ["generate", "repaint", "extract/drums", "lego/strings", "complete"]
    text = "\n".join(
        recommend([mk("comfyui", label, peak=11500) for label in core], {"memory_total_mib": 12282})
    )
    assert "Keep ComfyUI as the engine" in text
    assert "Fallback for R4" in text and "Fallback for R5" not in text
    assert "within 8%" in text
    none = "\n".join(recommend([mk("comfyui", "generate")], {}))
    assert "no single engine" in none and "Fallback for R5" in none and "no readings" in none
    assert "Build workflows/comfy/separate.json" in none


def test_markdown_renders_failures():
    r = JobResult(
        JobType.LEGO,
        "acestep-api",
        "lego/vocals",
        "failed",
        error="HTTP 500: bad\ntrace",
        submitted={"track_name": "vocals"},
    )
    md = render_markdown(
        type(
            "R",
            (),
            {"gpu": {}, "started_at": "now", "results": [r], "decisions": [], "engines": {}},
        )()
    )
    assert "Failures and skips" in md and "track_name" in md and "no GPU info" in md
