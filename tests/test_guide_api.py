"""The help routes through the real app."""

from __future__ import annotations

import dataclasses

from fastapi.testclient import TestClient

from hiphop_studio.api import create_app
from hiphop_studio.guide.llm import LlmStatus

from .guide_fakes import ScriptedLlm, kiln_ui, write_wiki
from .test_guide_service import GOOD


def client(settings, ace_engine, tmp_path, llm, **kw):
    settings = dataclasses.replace(settings, help_wiki_dir=write_wiki(tmp_path / "wiki"), **kw)
    app = create_app(settings, {"acestep-api": ace_engine}, processes={}, help_llm=llm)
    return TestClient(app)


def body(question="how do I stop thick pots from cracking?"):
    return {"question": question, "ui": kiln_ui().model_dump()}


def test_ask_returns_the_answer_and_a_tour(settings, ace_engine, tmp_path):
    with client(settings, ace_engine, tmp_path, ScriptedLlm(GOOD)) as c:
        res = c.post("/api/help/ask", json=body())
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "tour" and data["model"] == "scripted-1b"
    assert data["tour"][0] == {
        "target": "ramp",
        "action": "choose",
        "value": "Slow",
        "shape": "circle",
        "title": "Slow the ramp",
        "body": "A slow ramp is gentler on thick pieces.",
        "already": False,
        "locked": False,
    }
    assert data["sources"][0]["title"] == "Firing"


def test_status_says_what_the_person_needs_to_fix(settings, ace_engine, tmp_path):
    down = LlmStatus(False, None, "Ollama is not running at http://127.0.0.1:11434.")
    with client(settings, ace_engine, tmp_path, ScriptedLlm(status=down)) as c:
        data = c.get("/api/help/status").json()
    assert data["enabled"] and data["wiki"]["pages"] == 3
    assert data["llm"]["reachable"] is False and "Ollama is not running" in data["llm"]["detail"]


def test_an_empty_or_too_long_question_is_refused(settings, ace_engine, tmp_path):
    with client(settings, ace_engine, tmp_path, ScriptedLlm()) as c:
        assert c.post("/api/help/ask", json=body("")).status_code == 422
        assert c.post("/api/help/ask", json=body("x" * 501)).status_code == 422
        assert c.post("/api/help/ask", json={"ui": {}}).status_code == 422


def test_a_snapshot_with_an_unknown_kind_of_control_is_refused(settings, ace_engine, tmp_path):
    ui = kiln_ui().model_dump()
    ui["anchors"][0]["kind"] = "teleporter"
    with client(settings, ace_engine, tmp_path, ScriptedLlm()) as c:
        assert c.post("/api/help/ask", json={"question": "hi", "ui": ui}).status_code == 422


def test_help_can_be_turned_off(settings, ace_engine, tmp_path):
    with client(settings, ace_engine, tmp_path, ScriptedLlm(), help_enabled=False) as c:
        assert c.post("/api/help/ask", json=body()).status_code == 404
        assert c.get("/api/help/status").json()["enabled"] is False


def test_a_second_question_while_one_runs_gets_a_polite_refusal(settings, ace_engine, tmp_path):
    llm = ScriptedLlm(GOOD)
    with client(settings, ace_engine, tmp_path, llm) as c:
        service = c.app.state.help
        assert service._busy.acquire(blocking=False)
        res = c.post("/api/help/ask", json=body())
        service._busy.release()
    assert res.status_code == 429 and "Still working" in res.json()["detail"]


def test_the_help_command_prints_the_answer_and_the_steps(settings, tmp_path, monkeypatch, capsys):
    import json

    from hiphop_studio import cli, guide

    wiki = write_wiki(tmp_path / "wiki")
    (tmp_path / "ui.json").write_text(kiln_ui().model_dump_json(), encoding="utf-8")
    llm = ScriptedLlm(GOOD)
    monkeypatch.setattr(
        cli.Settings,
        "from_env",
        classmethod(lambda cls, *a, **k: dataclasses.replace(settings, help_wiki_dir=wiki)),
    )
    monkeypatch.setattr(guide.service, "build_llm", lambda s, http=None: llm)
    argv = [
        "help",
        "ask",
        "how do I stop thick pots from cracking?",
        "--ui",
        str(tmp_path / "ui.json"),
    ]
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "[tour] A slow ramp heats thick pieces gently" in out
    assert "1. ramp: choose Slow" in out and "2. start: click" in out
    assert "source: Firing > Slow or fast https://" in out

    assert cli.main(["help", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["wiki"]["pages"] == 3
