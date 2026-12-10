"""Start the engine a job needs, and only that one: 12 GB holds one model server at a time."""

from __future__ import annotations

import threading
from typing import Any

import httpx

from .config import Settings
from .engines.base import EngineError
from .engines.process import ManagedProcess


class EngineManager:
    def __init__(self, settings: Settings, processes: dict[str, ManagedProcess]) -> None:
        self.settings = settings
        self.processes = processes
        self._lock = threading.Lock()

    def ready_url(self, name: str) -> str:
        if name == "comfyui":
            return f"{self.settings.comfy_url}/system_stats"
        return f"{self.settings.acestep_url}/health"

    def is_ready(self, name: str) -> bool:
        proc = self.processes.get(name)
        if proc is not None:
            return proc.is_ready()
        try:
            return httpx.get(self.ready_url(name), timeout=2.0).status_code == 200
        except httpx.HTTPError:
            return False

    def ensure(self, name: str) -> None:
        """Make `name` ready, stopping any other engine this app started."""
        with self._lock:
            proc = self.processes.get(name)
            if proc is None:
                if self.is_ready(name):
                    return
                root = "HHS_COMFY_ROOT" if name == "comfyui" else "HHS_ACESTEP_ROOT"
                raise EngineError(
                    f"{name} is not running and {root} is not set, so the app cannot start it. "
                    f"Set {root} in .env (or start {name} yourself)."
                )
            for other_name, other in self.processes.items():
                if other_name != name and other.running and not other.attached:
                    other.stop()  # free the GPU for this engine
            proc.start()

    def stop(self, name: str | None = None) -> list[str]:
        """Stop engines this app started. Returns the names stopped."""
        stopped: list[str] = []
        with self._lock:
            for n, proc in self.processes.items():
                if (name is None or n == name) and proc.running and not proc.attached:
                    proc.stop()
                    stopped.append(n)
        return stopped

    def status(self, name: str) -> dict[str, Any]:
        proc = self.processes.get(name)
        return {
            "name": name,
            "ready": self.is_ready(name),
            "can_start": proc is not None,
            "started_by_app": bool(proc and proc.running and not proc.attached),
        }
