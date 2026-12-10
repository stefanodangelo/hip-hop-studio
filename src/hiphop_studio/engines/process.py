"""Start, wait for and stop an engine server process (ComfyUI, ACE-Step API)."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import httpx

from ..config import Settings
from .base import EngineError


def _group_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen, grace_s: float = 10.0) -> None:
    """Stop a process and its children (uv and .bat launchers spawn the real server)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False
        )
        try:
            proc.wait(grace_s)
        except subprocess.TimeoutExpired:
            pass
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(grace_s)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        proc.wait(5)


class ManagedProcess:
    """A server we started (and will stop), or one that was already running (we only attach)."""

    def __init__(
        self,
        name: str,
        command: Sequence[str],
        cwd: Path | None,
        ready_url: str,
        log_path: Path,
        startup_timeout_s: float = 300.0,
        env: Mapping[str, str] | None = None,
        poll_s: float = 1.0,
    ) -> None:
        self.name = name
        self.command = list(command)
        self.cwd = cwd
        self.ready_url = ready_url
        self.log_path = log_path
        self.startup_timeout_s = startup_timeout_s
        self.env = dict(env) if env else {}
        self.poll_s = poll_s
        self.attached = False
        self._proc: subprocess.Popen | None = None

    def is_ready(self) -> bool:
        try:
            return httpx.get(self.ready_url, timeout=2.0).status_code == 200
        except httpx.HTTPError:
            return False

    @property
    def running(self) -> bool:
        return self.attached or (self._proc is not None and self._proc.poll() is None)

    def log_tail(self, lines: int = 30) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "(no log)"
        return "\n".join(text.splitlines()[-lines:])

    def start(self) -> None:
        if self.is_ready():
            self.attached = True
            return
        if self._proc is None or self._proc.poll() is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", **self.env}
            with open(self.log_path, "ab") as log:
                try:
                    self._proc = subprocess.Popen(  # noqa: S603
                        self.command,
                        cwd=self.cwd,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        env=env,
                        **_group_kwargs(),
                    )
                except OSError as exc:
                    raise EngineError(
                        f"could not start {self.name}: {exc} (command: {self.command})"
                    ) from exc
        self.wait_ready()

    def wait_ready(self) -> None:
        deadline = time.monotonic() + self.startup_timeout_s
        while True:
            if self._proc is not None and self._proc.poll() is not None:
                raise EngineError(
                    f"{self.name} exited with code {self._proc.returncode} during startup.\n"
                    f"Last log lines ({self.log_path}):\n{self.log_tail()}"
                )
            if self.is_ready():
                return
            if time.monotonic() > deadline:
                self.stop()
                raise EngineError(
                    f"{self.name} was not ready at {self.ready_url} after "
                    f"{self.startup_timeout_s:g}s.\nLast log lines ({self.log_path}):\n"
                    f"{self.log_tail()}"
                )
            time.sleep(self.poll_s)

    def stop(self) -> None:
        if self.attached:
            self.attached = False  # not ours, leave it running
            return
        if self._proc is not None:
            kill_tree(self._proc)
            self._proc = None

    def __enter__(self) -> ManagedProcess:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def comfy_command(s: Settings) -> list[str]:
    return [
        str(s.comfy_python_path()),
        "main.py",
        "--listen",
        s.comfy_host,
        "--port",
        str(s.comfy_port),
        "--disable-auto-launch",
        *s.comfy_extra_args,
    ]


def comfy_process(s: Settings) -> ManagedProcess:
    if s.comfy_root is None:
        raise EngineError("HHS_COMFY_ROOT is not set (see .env.example)")
    return ManagedProcess(
        "comfyui",
        comfy_command(s),
        cwd=s.comfy_root,
        ready_url=f"{s.comfy_url}/system_stats",
        log_path=s.data_dir / "logs" / "comfyui.log",
        startup_timeout_s=s.startup_timeout_s,
    )


def acestep_process(s: Settings) -> ManagedProcess:
    if s.acestep_root is None:
        raise EngineError("HHS_ACESTEP_ROOT is not set (see .env.example)")
    env = {"ACESTEP_API_HOST": s.acestep_host, "ACESTEP_API_PORT": str(s.acestep_port)}
    if s.acestep_api_key:
        env["ACESTEP_API_KEY"] = s.acestep_api_key
    return ManagedProcess(
        "acestep-api",
        s.acestep_command,
        cwd=s.acestep_root,
        ready_url=f"{s.acestep_url}/health",
        log_path=s.data_dir / "logs" / "acestep-api.log",
        startup_timeout_s=s.startup_timeout_s,
        env=env,
    )
