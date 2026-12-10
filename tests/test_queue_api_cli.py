import time

from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.cli import build_parser, main
from hiphop_studio.jobs import JobSpec, JobType
from hiphop_studio.queue import JobQueue


def wait_done(get, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        rec = get()
        if rec["status"] in {"ok", "failed", "skipped"}:
            return rec
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_queue_runs_jobs_in_order(comfy_engine, ace_engine, tmp_path):
    q = JobQueue({"comfyui": comfy_engine, "acestep-api": ace_engine}, tmp_path, lambda: None, 0.01)
    try:
        a = q.submit("comfyui", JobSpec(JobType.GENERATE, duration_s=10))
        b = q.submit("acestep-api", JobSpec(JobType.GENERATE, duration_s=10))
        for jid in (a, b):
            end = time.time() + 10
            while q.get(jid).status in {"queued", "running"} and time.time() < end:
                time.sleep(0.02)
        assert q.get(a).status == "ok" and q.get(b).status == "ok"
        assert q.get(a).finished_at <= q.get(b).finished_at
        assert [r.id for r in q.all()] == [a, b]
    finally:
        q.close()


def test_api_flow(comfy_engine, ace_engine, settings):
    app = create_app(settings, {"comfyui": comfy_engine, "acestep-api": ace_engine}, processes={})
    with TestClient(app) as c:
        assert c.get("/health").json()["ok"] is True
        engines = c.get("/engines").json()
        assert engines["comfyui"]["supports"]["generate"] is True
        assert engines["comfyui"]["supports"]["lego"] is False
        assert c.post("/engines/comfyui/start").status_code == 404

        r = c.post(
            "/jobs",
            json={
                "backend": "acestep-api",
                "type": "generate",
                "prompt": "trap",
                "duration_s": 10,
                "bpm": 140,
            },
        )
        assert r.status_code == 202
        job = wait_done(lambda: c.get(f"/jobs/{r.json()['id']}").json())
        assert job["status"] == "ok" and job["result"]["outputs"]

        assert c.post("/jobs", json={"backend": "nope", "type": "generate"}).status_code == 404
        assert (
            c.post(
                "/jobs",
                json={"backend": "comfyui", "type": "lego", "track": "drums", "model": "base"},
            ).status_code
            == 422
        )
        assert c.get("/jobs/zzz").status_code == 404
        assert c.get("/spike/latest").status_code == 404
        assert len(c.get("/jobs").json()) == 1


def test_cli_parser_and_doctor_without_servers(monkeypatch, tmp_path, capsys):
    p = build_parser()
    ns = p.parse_args(["spike", "run", "--backend", "acestep", "--only", "lego", "--no-manage"])
    assert ns.backend == "acestep" and ns.only == ["lego"] and ns.no_manage
    monkeypatch.setenv("HHS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HHS_COMFY_PORT", "1")
    monkeypatch.setenv("HHS_ACESTEP_PORT", "1")
    code = main(["doctor"])
    out = capsys.readouterr().out
    assert code == 1  # no GPU / roots in the sandbox
    assert "not running" in out and "template generate.json: present" in out


def test_cli_no_matching_jobs(monkeypatch, capsys):
    monkeypatch.setenv("HHS_COMFY_PORT", "1")
    assert main(["spike", "run", "--only", "nonsense", "--no-manage"]) == 2
