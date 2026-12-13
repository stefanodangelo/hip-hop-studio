"""A small HTTP client for the HipHop Studio backend, shared by the `hhs` command line and the MCP
server, so that both do exactly what the browser app does and nothing else.

The client moves JSON. It does not hold songs or decide anything: the backend is the only writer
of `song.json`, owns the GPU queue and keeps the history. Everything a user can break lives there.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

DEFAULT_URL = "http://127.0.0.1:8100"

# What `hhs` exits with. 0 is success, so it is not here.
EXIT_CODES = {
    "server": 1,  # the backend failed or cannot do this (for example mp3 without ffmpeg)
    "invalid": 2,  # the request is wrong: unknown preset, bar past the end, bad value
    "unreachable": 3,  # the backend or the engine is not running, or the token is missing
    "failed": 4,  # a take or job ran and failed
    "refused": 5,  # the app's rules say no right now: a take is still being made, and so on
}


class HhsError(Exception):
    """Something the caller can act on. `kind` picks the exit code; `hint` says what to do."""

    def __init__(
        self, message: str, kind: str = "server", status: int | None = None, hint: str = ""
    ):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.hint = hint

    @property
    def exit_code(self) -> int:
        return EXIT_CODES.get(self.kind, 1)

    def __str__(self) -> str:
        text = super().__str__()
        return f"{text} {self.hint}".strip() if self.hint else text


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text.strip()[:300] or response.reason_phrase
    detail = body.get("detail", body) if isinstance(body, dict) else body
    if isinstance(detail, list):  # FastAPI validation errors
        parts = []
        for item in detail:
            if isinstance(item, dict):
                where = ".".join(str(x) for x in item.get("loc", ())[1:])
                parts.append(
                    f"{where}: {item.get('msg', '')}" if where else str(item.get("msg", ""))
                )
            else:
                parts.append(str(item))
        return "; ".join(p for p in parts if p)
    return str(detail)


def env_connection(env: Mapping[str, str] | None = None) -> tuple[str, str | None]:
    """The app's address and access token from HHS_URL and HHS_ACCESS_TOKEN."""
    env = os.environ if env is None else env
    return env.get("HHS_URL") or DEFAULT_URL, env.get("HHS_ACCESS_TOKEN") or None


class HhsClient:
    def __init__(
        self,
        url: str = DEFAULT_URL,
        token: str | None = None,
        http: httpx.Client | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.url = url.rstrip("/")
        headers = {"x-hhs-token": token} if token else {}
        if http is None:
            http = httpx.Client(base_url=self.url, headers=headers, timeout=timeout)
        else:  # tests hand in a client that talks to the app in-process
            http.headers.update(headers)
            self.url = str(http.base_url).rstrip("/") or self.url
        self.http = http

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> HhsClient:
        return cls(*env_connection(env))

    def close(self) -> None:
        self.http.close()

    # -- plumbing ---------------------------------------------------------------------------------
    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.http.request(method, path, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
            raise HhsError(
                f"HipHop Studio is not running at {self.url}.",
                "unreachable",
                hint="Start it with `hhs serve`, or set HHS_URL if it runs elsewhere.",
            ) from exc
        except httpx.TimeoutException as exc:
            raise HhsError(
                f"HipHop Studio at {self.url} did not answer in time.",
                "unreachable",
                hint="A model may be loading; try again in a moment.",
            ) from exc
        if response.is_success:
            return response
        text, status = _detail(response), response.status_code
        if status == 401:
            raise HhsError(
                "The backend asked for an access token.",
                "unreachable",
                status,
                "Set HHS_ACCESS_TOKEN to the token that `hhs serve --lan` printed.",
            )
        if status == 404:
            raise HhsError(text or "not found", "invalid", status)
        if status == 409:
            raise HhsError(text, "refused", status)
        if status == 422:
            raise HhsError(text, "invalid", status)
        raise HhsError(text or f"the backend answered {status}", "server", status)

    def json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.request(method, path, **kwargs)
        return response.json() if response.content else None

    def _song(self, song_id: str, suffix: str = "") -> str:
        return f"/api/projects/{song_id}{suffix}"

    def _take(self, song_id: str, take_id: str, suffix: str = "") -> str:
        return f"/api/projects/{song_id}/takes/{take_id}{suffix}"

    # -- the app and its engine -------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        return self.json("GET", "/health")

    def engines(self) -> dict[str, Any]:
        return self.json("GET", "/engines")

    def meta(self) -> dict[str, Any]:
        return self.json("GET", "/api/meta")

    def engine_start(self) -> dict[str, Any]:
        return self.json("POST", "/api/engine/start")

    def engine_stop(self) -> dict[str, Any]:
        return self.json("POST", "/api/engine/stop")

    def jobs(self) -> list[dict[str, Any]]:
        return self.json("GET", "/jobs")

    def job(self, job_id: str) -> dict[str, Any]:
        return self.json("GET", f"/jobs/{job_id}")

    # -- songs ------------------------------------------------------------------------------------
    def songs(self) -> list[dict[str, Any]]:
        return self.json("GET", "/api/projects")

    def song(self, song_id: str) -> dict[str, Any]:
        return self.json("GET", self._song(song_id))

    def create_song(self, title: str = "", subgenre: str = "trap") -> dict[str, Any]:
        return self.json("POST", "/api/projects", json={"title": title, "subgenre": subgenre})

    def rename_song(self, song_id: str, title: str) -> dict[str, Any]:
        return self.json("PATCH", self._song(song_id), json={"title": title})

    def delete_song(self, song_id: str) -> None:
        self.request("DELETE", self._song(song_id))

    def put_brief(self, song_id: str, brief: dict[str, Any]) -> dict[str, Any]:
        return self.json("PUT", self._song(song_id, "/brief"), json=brief)

    def preview(self, brief: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", "/api/preview", json=brief)

    def put_arrangement(self, song_id: str, arrangement: dict[str, Any]) -> dict[str, Any]:
        return self.json("PUT", self._song(song_id, "/arrangement"), json=arrangement)

    # -- making takes -----------------------------------------------------------------------------
    def generate(self, song_id: str, takes: int | None = None) -> dict[str, Any]:
        return self.json("POST", self._song(song_id, "/generate"), json={"takes": takes})

    def generate_song(self, song_id: str, takes: int | None = None) -> dict[str, Any]:
        return self.json("POST", self._song(song_id, "/generate-song"), json={"takes": takes})

    def edit(self, song_id: str, take_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/edit"), json=body)

    def copy_section(self, song_id: str, take_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/copy"), json=body)

    def beat_switch(self, song_id: str, take_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/beat-switch"), json=body)

    def vocals(self, song_id: str, take_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/vocals"), json=body)

    def vocals_clear(self, song_id: str, take_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/vocals/clear"), json=body)

    def add_instrument(self, song_id: str, take_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/instrument"), json=body)

    # -- samples ----------------------------------------------------------------------------------
    def sample(self, song_id: str) -> dict[str, Any]:
        return self.json("GET", self._song(song_id, "/sample"))

    def sample_select(self, song_id: str, file: str) -> dict[str, Any]:
        return self.json("POST", self._song(song_id, "/sample/select"), json={"file": file})

    def sample_config(self, song_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self.json("POST", self._song(song_id, "/sample/config"), json=patch)

    def sample_generate(self, song_id: str, description: str, count: int = 1) -> dict[str, Any]:
        body = {"description": description, "count": count}
        return self.json("POST", self._song(song_id, "/sample/generate"), json=body)

    def sample_clear(self, song_id: str) -> dict[str, Any]:
        return self.json("POST", self._song(song_id, "/sample/clear"))

    # -- takes ------------------------------------------------------------------------------------
    def rate(self, song_id: str, take_id: str, rating: str | None) -> dict[str, Any]:
        return self.json("POST", self._take(song_id, take_id, "/rating"), json={"rating": rating})

    def delete_take(self, song_id: str, take_id: str) -> dict[str, Any]:
        return self.json("DELETE", self._take(song_id, take_id))

    def analysis(self, song_id: str, take_id: str) -> dict[str, Any]:
        return self.json("GET", self._take(song_id, take_id, "/analysis"))

    # -- files ------------------------------------------------------------------------------------
    def assets(self, song_id: str) -> list[dict[str, Any]]:
        return self.json("GET", self._song(song_id, "/assets"))

    def upload_asset(self, song_id: str, path: Path, kind: str = "tag") -> dict[str, Any]:
        with path.open("rb") as handle:
            files = {"file": (path.name, handle)}
            return self.json(
                "POST", self._song(song_id, "/assets"), params={"kind": kind}, files=files
            )

    def _download(self, path: str, dest_dir: Path, params: dict[str, str] | None = None) -> Path:
        response = self.request("GET", path, params=params)
        disposition = response.headers.get("content-disposition", "")
        match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', disposition)
        name = re.sub(r"[^\w.-]", "_", match.group(1)) if match else "download.bin"
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / name
        target.write_bytes(response.content)
        return target

    def export(self, song_id: str, take_id: str, fmt: str, dest_dir: Path) -> Path:
        return self._download(self._take(song_id, take_id, "/export"), dest_dir, {"format": fmt})

    def stems(self, song_id: str, take_id: str, dest_dir: Path) -> Path:
        return self._download(self._take(song_id, take_id, "/stems"), dest_dir)
