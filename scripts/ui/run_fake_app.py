"""Runs the whole app on port 8123 against the fake engines, for the browser smoke scripts."""

import os, sys, threading, time, dataclasses
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
import uvicorn
from fastapi.testclient import TestClient
from hiphop_studio.api import create_app
from hiphop_studio.config import Settings
from hiphop_studio.engines import AceStepEngine, ComfyClient, ComfyEngine, MiniMaxEngine
from tests.guide_fakes import ControlsLlm
from tests.fakes import FakeSeparator, make_acestep_app, make_comfy_app, make_minimax_app
import httpx


def _scripted_reply(system, user, schema):
    """HHS_UI_HELP_REPLY names a JSON file with the model's reply, read at each question."""
    import json

    return json.loads(Path(os.environ["HHS_UI_HELP_REPLY"]).read_text())


class FakeProc:
    attached = True
    running = True

    def is_ready(self):
        return True

    def start(self):
        pass

    def stop(self):
        pass


s = dataclasses.replace(
    Settings(),
    data_dir=Path(os.environ.get("HHS_UI_DATA", "/tmp/hhs_ui")),
    acestep_turbo_model="t",
    acestep_base_model="b",
    job_timeout_s=30,
    minimax_api_key="fake-key",
)
ace = AceStepEngine(s, http=TestClient(make_acestep_app(band_stems=True)), poll_s=0.05)
minimax = MiniMaxEngine(s, http=TestClient(make_minimax_app(api_key="fake-key", bars=32, vocals=True)))
comfy = ComfyEngine(ComfyClient("http://x", http=TestClient(make_comfy_app()), poll_s=0), s)
app = create_app(
    s,
    {"acestep-api": ace, "comfyui": comfy, "minimax-api": minimax, "separator": FakeSeparator()},
    processes={"acestep-api": FakeProc()},
    help_llm=ControlsLlm(pick=_scripted_reply) if os.environ.get("HHS_UI_HELP_REPLY") else ControlsLlm(),
)
uvicorn.run(app, host="127.0.0.1", port=8123, log_level="warning")
