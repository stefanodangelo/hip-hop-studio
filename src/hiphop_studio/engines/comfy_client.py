"""Thin client for ComfyUI's HTTP API. Polls /history instead of using the WebSocket (R0 does not
need progress events; the WebSocket arrives with the Studio in R3)."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from .base import EngineError


class ComfyError(EngineError):
    pass


class ComfyValidationError(ComfyError):
    """ComfyUI rejected the graph before running it (HTTP 400)."""


def format_node_errors(body: dict[str, Any]) -> str:
    parts: list[str] = []
    err = body.get("error")
    if isinstance(err, dict):
        parts.append(f"{err.get('type', 'error')}: {err.get('message', '')}".strip(": "))
        if err.get("details"):
            parts.append(str(err["details"]))
    for node_id, info in (body.get("node_errors") or {}).items():
        cls = info.get("class_type", "?")
        for e in info.get("errors", []):
            detail = f" ({e['details']})" if e.get("details") else ""
            parts.append(f"node {node_id} [{cls}]: {e.get('message', '')}{detail}")
    return "; ".join(p for p in parts if p) or str(body)[:500]


class ComfyClient:
    def __init__(
        self,
        base_url: str,
        http: httpx.Client | None = None,
        poll_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = http or httpx.Client(base_url=base_url, timeout=60.0)
        self.poll_s = poll_s
        self._sleep = sleep
        self.client_id = uuid.uuid4().hex

    @staticmethod
    def _check(r: httpx.Response) -> httpx.Response:
        if r.status_code >= 400:
            raise ComfyError(
                f"{r.request.method} {r.request.url.path} -> HTTP {r.status_code}: {r.text[:800]}"
            )
        return r

    def system_stats(self) -> dict[str, Any]:
        return self._check(self.http.get("/system_stats")).json()

    def object_info(self, node_class: str | None = None) -> dict[str, Any]:
        path = "/object_info" + (f"/{node_class}" if node_class else "")
        return self._check(self.http.get(path)).json()

    def upload_audio(self, path: Path) -> str:
        """Put a file in ComfyUI's input folder (the image endpoint accepts any file)."""
        r = self.http.post(
            "/upload/image",
            files={"image": (path.name, path.read_bytes(), "application/octet-stream")},
            data={"type": "input", "overwrite": "true"},
        )
        body = self._check(r).json()
        name = body["name"]
        sub = body.get("subfolder") or ""
        return f"{sub}/{name}" if sub else name

    def queue_prompt(self, graph: dict[str, Any]) -> str:
        r = self.http.post("/prompt", json={"prompt": graph, "client_id": self.client_id})
        if r.status_code == 400:
            try:
                raise ComfyValidationError(format_node_errors(r.json()))
            except ValueError:
                raise ComfyValidationError(r.text[:500]) from None
        return self._check(r).json()["prompt_id"]

    @staticmethod
    def _execution_error(status: dict[str, Any]) -> str:
        for item in status.get("messages", []):
            if isinstance(item, list) and len(item) == 2 and item[0] == "execution_error":
                data = item[1] or {}
                node = f"node {data.get('node_id', '?')} [{data.get('node_type', '?')}]"
                return f"{node}: {data.get('exception_message', 'execution error')}".strip()
        return "execution error (no message in history)"

    def wait(self, prompt_id: str, timeout_s: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        while True:
            body = self._check(self.http.get(f"/history/{prompt_id}")).json()
            entry = body.get(prompt_id)
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    raise ComfyError(self._execution_error(status))
                if status.get("completed", status.get("status_str") == "success"):
                    return entry
            if time.monotonic() > deadline:
                try:
                    self.interrupt()
                except ComfyError:
                    pass
                raise ComfyError(f"timed out after {timeout_s:g}s waiting for prompt {prompt_id}")
            self._sleep(self.poll_s)

    @staticmethod
    def audio_files(entry: dict[str, Any]) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] = []
        for node_out in (entry.get("outputs") or {}).values():
            files.extend(node_out.get("audio", []) or [])
        return files

    def download(self, f: dict[str, Any]) -> bytes:
        r = self.http.get(
            "/view",
            params={
                "filename": f["filename"],
                "subfolder": f.get("subfolder", ""),
                "type": f.get("type", "output"),
            },
        )
        return self._check(r).content

    def free(self) -> None:
        self._check(self.http.post("/free", json={"unload_models": True, "free_memory": True}))

    def interrupt(self) -> None:
        self._check(self.http.post("/interrupt"))
