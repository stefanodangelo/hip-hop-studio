"""Engine adapter for MiniMax Music (R6): whole-song drafts from text and lyrics.

Endpoint, fields and error codes follow MiniMax's published API reference for
POST /v1/music_generation (model music-3.0, prompt up to 2000 characters, lyrics up to 3500 with
section tags such as [Verse] and [Chorus], hex audio in data.audio, base_resp.status_code 0 on
success). It was written from the reference and tested against a fake server only: see
docs/NOT_COVERED.md. It does one thing, a draft. Every edit afterwards runs on ACE-Step."""

from __future__ import annotations

import binascii
import uuid
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings
from ..jobs import JobSpec, JobType
from .base import Engine, EngineError, RunOutput, UnsupportedJob

MAX_PROMPT = 2000
MAX_LYRICS = 3500
ERRORS = {
    1002: "MiniMax says you are sending too many requests. Wait a minute and try again.",
    1004: "MiniMax did not accept the API key. Check HHS_MINIMAX_API_KEY.",
    2049: "MiniMax did not accept the API key. Check HHS_MINIMAX_API_KEY.",
    1008: "The MiniMax account has no balance left.",
    1026: "MiniMax flagged the text of this draft and made nothing. Change the lyrics or notes.",
    2013: "MiniMax refused the request settings.",
}


def sniff_extension(data: bytes) -> str:
    """The file type of what MiniMax sent, from its first bytes (we asked for mp3)."""
    if data[:4] == b"RIFF":
        return ".wav"
    if data[:4] == b"fLaC":
        return ".flac"
    return ".mp3"


class MiniMaxEngine(Engine):
    name = "minimax-api"

    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.settings = settings
        self.http = http or httpx.Client(
            base_url=settings.minimax_url, timeout=settings.minimax_timeout_s
        )

    def supports(self, job_type: JobType) -> tuple[bool, str]:
        if job_type is not JobType.GENERATE:
            return False, "MiniMax only makes whole-song drafts; edits run on ACE-Step"
        if not self.settings.minimax_api_key:
            return False, "set HHS_MINIMAX_API_KEY in .env"
        return True, ""

    def body(self, spec: JobSpec) -> dict[str, Any]:
        instrumental = bool(spec.extra.get("instrumental", False))
        body: dict[str, Any] = {
            "model": self.settings.minimax_model,
            "prompt": spec.prompt[:MAX_PROMPT],
            "audio_setting": {"sample_rate": 44100, "bitrate": 256000, "format": "mp3"},
            "output_format": "hex",
        }
        if instrumental:
            body["is_instrumental"] = True
        else:
            body["lyrics"] = spec.lyrics
        return body

    def run(self, spec: JobSpec, out_dir: Path) -> RunOutput:
        ok, why = self.supports(spec.type)
        if not ok:
            raise UnsupportedJob(why)
        body = self.body(spec)
        if "lyrics" in body and not 1 <= len(body["lyrics"]) <= MAX_LYRICS:
            raise EngineError(f"the lyrics must be 1 to {MAX_LYRICS} characters")
        try:
            response = self.http.post(
                "/v1/music_generation",
                json=body,
                headers={"Authorization": f"Bearer {self.settings.minimax_api_key}"},
            )
        except httpx.TimeoutException as exc:
            raise EngineError("MiniMax did not answer in time") from exc
        except httpx.HTTPError as exc:
            raise EngineError(f"could not reach MiniMax: {exc}") from exc
        if response.status_code in (401, 403):
            raise EngineError(ERRORS[1004])
        if response.status_code >= 400:
            raise EngineError(f"MiniMax answered HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise EngineError("MiniMax sent something that is not JSON") from exc
        base = payload.get("base_resp") or {}
        code = int(base.get("status_code", 0) or 0)
        if code != 0:
            raise EngineError(
                ERRORS.get(code) or f"MiniMax error {code}: {base.get('status_msg', '')}"
            )
        data = payload.get("data") or {}
        if int(data.get("status", 2) or 2) != 2:
            raise EngineError("MiniMax has not finished the draft (status 1): try again")
        hex_audio = data.get("audio")
        if not hex_audio:
            raise EngineError("MiniMax finished but sent no audio")
        try:
            audio = binascii.unhexlify(hex_audio)
        except (binascii.Error, ValueError) as exc:
            raise EngineError("MiniMax sent audio that could not be decoded") from exc
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"minimax-{uuid.uuid4().hex[:8]}{sniff_extension(audio)}"
        path.write_bytes(audio)
        submitted = {k: v for k, v in body.items() if k != "lyrics"}
        submitted["lyrics_chars"] = len(body.get("lyrics", ""))
        notes = []
        extra = payload.get("extra_info") or {}
        if extra.get("music_duration"):
            notes.append(f"MiniMax reports a duration of {extra['music_duration']}")
        return RunOutput([path], submitted, notes)

    def describe(self) -> dict[str, Any]:
        return {
            "engine": self.name,
            "model": self.settings.minimax_model,
            "url": self.settings.minimax_url,
        }
