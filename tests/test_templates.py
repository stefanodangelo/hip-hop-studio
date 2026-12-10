import json

import pytest

from hiphop_studio.config import REPO_ROOT
from hiphop_studio.engines import TemplateError, bind, lint, load_template, placeholders

from .fakes import COMFY_OBJECT_INFO

GENERATE = REPO_ROOT / "workflows" / "comfy" / "generate.json"


def test_placeholders_found():
    t = load_template(GENERATE)
    assert {"checkpoint", "tags", "seed", "duration", "filename_prefix"} <= placeholders(t)


def test_bind_keeps_types_for_whole_values():
    out = bind(
        {"1": {"class_type": "X", "inputs": {"seed": "{{seed}}", "name": "a-{{seed}}"}}},
        {"seed": 7},
    )
    assert out["1"]["inputs"] == {"seed": 7, "name": "a-7"}


def test_bind_reports_missing_params():
    with pytest.raises(TemplateError, match="seed"):
        bind({"1": {"class_type": "X", "inputs": {"seed": "{{seed}}"}}}, {})


def test_bind_does_not_mutate_template():
    t = {"1": {"class_type": "X", "inputs": {"a": "{{a}}"}}}
    bind(t, {"a": 1})
    assert t["1"]["inputs"]["a"] == "{{a}}"


def test_load_rejects_ui_format(tmp_path):
    p = tmp_path / "ui.json"
    p.write_text(json.dumps({"nodes": [], "links": []}))
    with pytest.raises(TemplateError, match="API format"):
        load_template(p)


def test_shipped_generate_template_lints_clean_against_known_schema():
    assert lint(load_template(GENERATE), COMFY_OBJECT_INFO) == []


def test_lint_catches_problems():
    t = {
        "1": {"class_type": "Nope", "inputs": {}},
        "2": {
            "class_type": "KSampler",
            "inputs": {"model": ["9", 0], "sampler_name": "bad", "extra": 1, "seed": 1},
        },
        "3": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["2", 4], "vae": ["2", 0]}},
    }
    msgs = [str(i) for i in lint(t, COMFY_OBJECT_INFO)]
    joined = "\n".join(msgs)
    assert "not installed" in joined
    assert "links to missing node 9" in joined
    assert "not in options" in joined
    assert "unknown input 'extra'" in joined
    assert "required input 'steps' missing" in joined
    assert "uses output 4" in joined
