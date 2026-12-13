"""The language model behind the help assistant, over HTTP, answering in JSON that fits a schema.

Two kinds of server are supported, chosen by ``HHS_HELP_PROVIDER``:

- ``ollama``: Ollama's own ``/api/chat``. Its ``format`` field takes a JSON schema and constrains
  decoding to it, so the reply is always valid JSON of the right shape.
- ``openai``: any server with ``/v1/chat/completions`` and ``response_format`` (llama.cpp's
  server, LM Studio, vLLM, a hosted free tier).

Both are written from the public API references and tested against fake servers only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ..config import Settings

KEEP_ALIVE = "10m"  # how long Ollama keeps the model in memory after an answer


class LlmError(RuntimeError):
    """The model could not be reached or did not answer usably. The text is for the person."""


@dataclass
class LlmStatus:
    reachable: bool
    model_present: bool | None = None  # None when the server cannot say
    detail: str = ""
    models: list[str] = field(default_factory=list)


class LlmClient(Protocol):
    provider: str
    model: str

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], max_tokens: int = 1024
    ) -> dict[str, Any]: ...

    def status(self) -> LlmStatus: ...


def parse_json_object(text: str) -> dict[str, Any]:
    """The JSON object in a model's reply, even when it wraps it in a code fence or a sentence."""
    text = text.strip()
    for candidate in (text, text[text.find("{") : text.rfind("}") + 1]):
        try:
            value = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    raise LlmError("The help model did not answer in the expected format.")


def _unreachable(url: str, exc: Exception) -> LlmError:
    if isinstance(exc, httpx.TimeoutException):
        return LlmError("The help model took too long to answer.")
    return LlmError(f"The help model is not running at {url}.")


def _same_model(wanted: str, have: str) -> bool:
    def norm(name: str) -> str:
        return name.removesuffix(":latest")

    return norm(wanted) == norm(have)


class OllamaClient:
    provider = "ollama"

    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.settings = settings
        self.model = settings.help_model
        self.http = http or httpx.Client(
            base_url=settings.help_url, timeout=settings.help_timeout_s
        )

    def _body(self, system: str, user: str, schema: dict[str, Any], max_tokens: int) -> dict:
        options: dict[str, Any] = {
            "temperature": 0.1,
            "num_predict": max_tokens,  # without a cap a small model can loop for minutes
            "num_ctx": self.settings.help_context,
        }
        if self.settings.help_device == "cpu":
            options["num_gpu"] = 0  # no layers on the GPU: leave its memory to the engine
        return {
            "model": self.model,
            "stream": False,
            "think": False,  # thinking models would spend the token cap before the JSON
            "format": schema,
            "keep_alive": KEEP_ALIVE,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": options,
        }

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], max_tokens: int = 1024
    ) -> dict[str, Any]:
        body = self._body(system, user, schema, max_tokens)
        try:
            res = self.http.post("/api/chat", json=body)
            if res.status_code == 400 and "think" in res.text.lower():
                body.pop("think")  # an older server or a model that has no thinking switch
                res = self.http.post("/api/chat", json=body)
        except httpx.HTTPError as exc:
            raise _unreachable(self.settings.help_url, exc) from exc
        if res.status_code == 404:
            raise LlmError(f"Ollama has no model {self.model!r}. Run: ollama pull {self.model}")
        if res.status_code >= 400:
            raise LlmError(f"The help model returned an error ({res.status_code}).")
        try:
            content = res.json()["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LlmError("The help model sent a reply that could not be read.") from exc
        return parse_json_object(content)

    def status(self) -> LlmStatus:
        try:
            res = self.http.get("/api/tags", timeout=3.0)
            res.raise_for_status()
            names = [m.get("name", "") for m in res.json().get("models", [])]
        except (httpx.HTTPError, ValueError):
            return LlmStatus(False, None, f"Ollama is not running at {self.settings.help_url}.")
        present = any(_same_model(self.model, n) for n in names)
        detail = (
            "" if present else f"Model {self.model!r} is not installed: ollama pull {self.model}"
        )
        return LlmStatus(True, present, detail, names)


class OpenAICompatClient:
    provider = "openai"

    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.settings = settings
        self.model = settings.help_model
        headers = (
            {"Authorization": f"Bearer {settings.help_api_key}"} if settings.help_api_key else {}
        )
        self.http = http or httpx.Client(
            base_url=settings.help_url, timeout=settings.help_timeout_s, headers=headers
        )
        self._headers = headers

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], max_tokens: int = 1024
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "help_answer", "schema": schema, "strict": True},
            },
        }
        try:
            res = self.http.post("/v1/chat/completions", json=body, headers=self._headers)
            if res.status_code == 400:  # no schema support: ask for plain JSON instead
                body["response_format"] = {"type": "json_object"}
                res = self.http.post("/v1/chat/completions", json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise _unreachable(self.settings.help_url, exc) from exc
        if res.status_code in (401, 403):
            raise LlmError("The help server did not accept the API key. Check HHS_HELP_API_KEY.")
        if res.status_code == 429:
            raise LlmError("The help server says too many requests. Wait a minute and try again.")
        if res.status_code >= 400:
            raise LlmError(f"The help model returned an error ({res.status_code}).")
        try:
            content = res.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LlmError("The help model sent a reply that could not be read.") from exc
        return parse_json_object(content)

    def status(self) -> LlmStatus:
        try:
            res = self.http.get("/v1/models", timeout=3.0, headers=self._headers)
            res.raise_for_status()
            names = [m.get("id", "") for m in res.json().get("data", [])]
        except (httpx.HTTPError, ValueError):
            return LlmStatus(False, None, f"No server answering at {self.settings.help_url}.")
        present = any(_same_model(self.model, n) for n in names) if names else None
        detail = "" if present in (True, None) else f"Model {self.model!r} is not listed."
        return LlmStatus(True, present, detail, names)


def build_llm(settings: Settings, http: httpx.Client | None = None) -> LlmClient:
    if settings.help_provider == "openai":
        return OpenAICompatClient(settings, http)
    return OllamaClient(settings, http)
