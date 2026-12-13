"""The language model clients, against fake Ollama and OpenAI-style servers."""

from __future__ import annotations

import dataclasses

import httpx
import pytest
from fastapi.testclient import TestClient

from hiphop_studio.config import Settings
from hiphop_studio.guide.llm import (
    LlmError,
    OllamaClient,
    OpenAICompatClient,
    build_llm,
    parse_json_object,
)

from .guide_fakes import make_ollama_app, make_openai_app

SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}}


def cfg(**kw) -> Settings:
    return dataclasses.replace(Settings(), **{"help_model": "m:1b", "help_context": 4096, **kw})


def test_ollama_gets_the_schema_a_token_cap_and_no_gpu_layers():
    app = make_ollama_app({"answer": "hi"})
    out = OllamaClient(cfg(), TestClient(app)).chat_json("sys", "usr", SCHEMA, max_tokens=321)
    assert out == {"answer": "hi"}
    body = app.state.fake["bodies"][0]
    assert body["format"] == SCHEMA and body["stream"] is False and body["think"] is False
    assert body["options"]["num_predict"] == 321
    assert body["options"]["num_ctx"] == 4096
    assert body["options"]["num_gpu"] == 0  # CPU: the engine keeps the graphics memory
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_ollama_may_use_the_gpu_when_asked_to():
    app = make_ollama_app({"answer": "hi"})
    OllamaClient(cfg(help_device="auto"), TestClient(app)).chat_json("s", "u", SCHEMA)
    assert "num_gpu" not in app.state.fake["bodies"][0]["options"]


def test_ollama_retries_without_think_when_the_server_rejects_it():
    app = make_ollama_app({"answer": "hi"}, reject_think=True)
    assert OllamaClient(cfg(), TestClient(app)).chat_json("s", "u", SCHEMA) == {"answer": "hi"}
    first, second = app.state.fake["bodies"]
    assert "think" in first and "think" not in second


def test_a_model_that_is_not_installed_says_how_to_get_it():
    app = make_ollama_app({"answer": "hi"}, models=("other:1b",))
    with pytest.raises(LlmError, match="ollama pull m:1b"):
        OllamaClient(cfg(), TestClient(app)).chat_json("s", "u", SCHEMA)


def test_json_in_a_code_fence_or_a_sentence_is_still_read():
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('Sure! {"a": {"b": 2}} Hope that helps.') == {"a": {"b": 2}}
    with pytest.raises(LlmError):
        parse_json_object("no json here")
    with pytest.raises(LlmError):
        parse_json_object("[1, 2]")


def test_a_reply_that_is_not_json_is_an_error_for_the_person():
    app = make_ollama_app("I cannot do that.")
    with pytest.raises(LlmError, match="expected format"):
        OllamaClient(cfg(), TestClient(app)).chat_json("s", "u", SCHEMA)


def test_no_server_is_an_error_that_names_the_address():
    client = httpx.Client(base_url="http://127.0.0.1:9", timeout=2)
    with pytest.raises(LlmError, match="127.0.0.1:11434"):
        OllamaClient(cfg(), client).chat_json("s", "u", SCHEMA)


def test_ollama_status_tells_running_from_installed():
    ok = OllamaClient(cfg(), TestClient(make_ollama_app(models=("m:1b", "x")))).status()
    assert ok.reachable and ok.model_present and ok.detail == ""
    missing = OllamaClient(cfg(), TestClient(make_ollama_app(models=("x",)))).status()
    assert missing.reachable and missing.model_present is False
    assert "ollama pull m:1b" in missing.detail
    down = OllamaClient(cfg(), httpx.Client(base_url="http://127.0.0.1:9")).status()
    assert not down.reachable and "not running" in down.detail


def test_ollama_latest_tag_counts_as_the_same_model():
    status = OllamaClient(
        cfg(help_model="m"), TestClient(make_ollama_app(models=("m:latest",)))
    ).status()
    assert status.model_present is True


def test_openai_style_server_gets_a_strict_schema_and_the_key():
    app = make_openai_app({"answer": "hi"}, api_key="k1")
    client = OpenAICompatClient(cfg(help_provider="openai", help_api_key="k1"), TestClient(app))
    assert client.chat_json("s", "u", SCHEMA, 99) == {"answer": "hi"}
    body = app.state.fake["bodies"][0]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["max_tokens"] == 99
    assert app.state.fake["auth"] == ["Bearer k1"]


def test_openai_style_server_without_schema_support_is_asked_for_plain_json():
    app = make_openai_app({"answer": "hi"}, reject_schema=True)
    out = OpenAICompatClient(cfg(help_provider="openai"), TestClient(app)).chat_json(
        "s", "u", SCHEMA
    )
    assert out == {"answer": "hi"}
    assert [b["response_format"]["type"] for b in app.state.fake["bodies"]] == [
        "json_schema",
        "json_object",
    ]


def test_openai_style_wrong_key_is_named():
    app = make_openai_app(api_key="right")
    with pytest.raises(LlmError, match="HHS_HELP_API_KEY"):
        OpenAICompatClient(cfg(help_api_key="wrong"), TestClient(app)).chat_json("s", "u", SCHEMA)


def test_the_provider_setting_picks_the_client():
    assert isinstance(build_llm(cfg()), OllamaClient)
    assert isinstance(build_llm(cfg(help_provider="openai")), OpenAICompatClient)


def test_settings_read_the_help_variables():
    s = Settings.from_env(
        {
            "HHS_HELP_PROVIDER": "OpenAI",
            "HHS_HELP_URL": "http://box:8080/",
            "HHS_HELP_MODEL": "tiny",
            "HHS_HELP_DEVICE": "auto",
            "HHS_HELP_ENABLED": "0",
            "HHS_HELP_WIKI_DIR": "/tmp/w",
            "HHS_HELP_WIKI_URL": "",
        },
        dotenv=None,
    )
    assert (s.help_provider, s.help_url, s.help_model, s.help_device) == (
        "openai",
        "http://box:8080",
        "tiny",
        "auto",
    )
    assert s.help_enabled is False and str(s.help_wiki_dir) == "/tmp/w" and s.help_wiki_url is None
    d = Settings.from_env({}, dotenv=None)
    assert d.help_enabled and d.help_device == "cpu" and d.help_provider == "ollama"
