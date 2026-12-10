"""Runs the whole app on port 8123 against the fake engines, for the browser smoke scripts."""

import sys, threading, time, dataclasses
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
import uvicorn
from fastapi.testclient import TestClient
from hiphop_studio.api import create_app
from hiphop_studio.config import Settings
from hiphop_studio.engines import AceStepEngine, ComfyClient, ComfyEngine
from tests.fakes import make_acestep_app, make_comfy_app
import httpx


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
    data_dir=__import__("pathlib").Path("/tmp/hhs_ui"),
    acestep_turbo_model="t",
    acestep_base_model="b",
    job_timeout_s=30,
)
ace = AceStepEngine(s, http=TestClient(make_acestep_app()), poll_s=0.05)
comfy = ComfyEngine(ComfyClient("http://x", http=TestClient(make_comfy_app()), poll_s=0), s)
app = create_app(s, {"acestep-api": ace, "comfyui": comfy}, processes={"acestep-api": FakeProc()})
uvicorn.run(app, host="127.0.0.1", port=8123, log_level="warning")
