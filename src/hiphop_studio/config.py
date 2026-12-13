"""Settings, read from HHS_* environment variables and an optional .env file."""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_PREFIX = "HHS_"


def parse_dotenv(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines. Blank lines and lines starting with # are ignored."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _path(value: str | None) -> Path | None:
    return Path(value).expanduser() if value and value.strip() else None


def _words(value: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if not value or not value.strip():
        return default
    return tuple(tok.strip('"') for tok in shlex.split(value, posix=os.name != "nt"))


def _number(value: str | None, default: float) -> float:
    if value is None or value.strip() == "":
        return default
    return float(value)


@dataclass(frozen=True)
class Settings:
    # ComfyUI
    comfy_root: Path | None = None
    comfy_python: Path | None = None
    comfy_host: str = "127.0.0.1"
    comfy_port: int = 8188
    comfy_extra_args: tuple[str, ...] = ()
    comfy_checkpoint: str = "ace_step_1.5_turbo_aio.safetensors"
    comfy_base_checkpoint: str | None = None
    # ACE-Step REST API server
    acestep_root: Path | None = None
    acestep_command: tuple[str, ...] = ("uv", "run", "acestep-api")
    acestep_host: str = "127.0.0.1"
    acestep_port: int = 8001
    acestep_api_key: str | None = None
    acestep_turbo_model: str | None = None
    acestep_base_model: str | None = None
    acestep_thinking: bool = False
    acestep_track_field: str = "track_name"
    acestep_complete_field: str = "complete_track_classes"
    vocal_path: str = (
        "lego"  # "lego" (one job per layer and section) or "extract" (repaint, then extract)
    )
    acestep_lead_track: str = "vocals"
    acestep_backing_track: str = "backing_vocals"
    # Vocal separator: a venv of its own with the audio-separator package (and PyTorch)
    separator_python: Path | None = None
    separator_model: str = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    separator_model_dir: Path | None = (
        None  # where models are downloaded (default: data_dir/models)
    )
    separator_device: str = "auto"  # "auto" (GPU when PyTorch sees one) or "cpu"
    # App
    engine: str = "acestep-api"  # backend used for beat sketches: "acestep-api" or "comfyui"
    data_dir: Path = REPO_ROOT / "data"
    workflows_dir: Path = REPO_ROOT / "workflows"
    job_timeout_s: float = 1200.0
    startup_timeout_s: float = 300.0
    vram_poll_s: float = 0.5
    gpu_index: int = 0
    access_token: str | None = None  # required from other devices when serving on the LAN
    # MiniMax Music 3 (R6): optional whole-song drafts. The key is read from the environment only.
    minimax_api_key: str | None = None
    minimax_url: str = "https://api.minimax.io"
    minimax_model: str = "music-3.0"
    minimax_timeout_s: float = 600.0
    # Help assistant: a small local language model that reads the wiki and can guide you through
    # the screen. It runs on the CPU by default so it never competes with the engine for VRAM.
    help_enabled: bool = True
    help_provider: str = "ollama"  # "ollama" or "openai" (any OpenAI-compatible server)
    help_url: str = "http://127.0.0.1:11434"
    help_model: str = "qwen3.5:4b"
    help_api_key: str | None = None
    help_device: str = "cpu"  # "cpu" keeps the model off the GPU; "auto" lets the server decide
    help_timeout_s: float = 120.0
    help_context: int = 8192  # tokens of context asked of the model
    help_max_steps: int = 7
    help_wiki_dir: Path = REPO_ROOT / "docs" / "wiki"
    help_wiki_url: str | None = "https://github.com/stefanodangelo/hip-hop-studio/wiki"

    @property
    def comfy_url(self) -> str:
        return f"http://{self.comfy_host}:{self.comfy_port}"

    @property
    def acestep_url(self) -> str:
        return f"http://{self.acestep_host}:{self.acestep_port}"

    def comfy_python_path(self) -> Path:
        """The interpreter that runs ComfyUI: explicit setting, else the venv inside its folder."""
        if self.comfy_python is not None:
            return self.comfy_python
        if self.comfy_root is not None:
            for rel in (
                "venv/Scripts/python.exe",
                "venv/bin/python",
                ".venv/Scripts/python.exe",
                ".venv/bin/python",
                "../python_embeded/python.exe",
            ):
                candidate = self.comfy_root / rel
                if candidate.is_file():
                    return candidate
        return Path(sys.executable)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        dotenv: Path | None = REPO_ROOT / ".env",
    ) -> Settings:
        merged: dict[str, str] = {}
        if dotenv is not None and dotenv.is_file():
            merged.update(parse_dotenv(dotenv.read_text(encoding="utf-8")))
        merged.update(os.environ if env is None else env)

        def get(name: str) -> str | None:
            return merged.get(ENV_PREFIX + name)

        d = cls()
        return cls(
            comfy_root=_path(get("COMFY_ROOT")),
            comfy_python=_path(get("COMFY_PYTHON")),
            comfy_host=get("COMFY_HOST") or d.comfy_host,
            comfy_port=int(_number(get("COMFY_PORT"), d.comfy_port)),
            comfy_extra_args=_words(get("COMFY_ARGS"), ()),
            comfy_checkpoint=get("COMFY_CHECKPOINT") or d.comfy_checkpoint,
            comfy_base_checkpoint=get("COMFY_BASE_CHECKPOINT") or None,
            acestep_root=_path(get("ACESTEP_ROOT")),
            acestep_command=_words(get("ACESTEP_COMMAND"), d.acestep_command),
            acestep_host=get("ACESTEP_HOST") or d.acestep_host,
            acestep_port=int(_number(get("ACESTEP_PORT"), d.acestep_port)),
            acestep_api_key=get("ACESTEP_API_KEY") or None,
            acestep_turbo_model=get("ACESTEP_TURBO_MODEL") or None,
            acestep_base_model=get("ACESTEP_BASE_MODEL") or None,
            acestep_thinking=_flag(get("ACESTEP_THINKING"), d.acestep_thinking),
            acestep_track_field=get("ACESTEP_TRACK_FIELD") or d.acestep_track_field,
            acestep_complete_field=get("ACESTEP_COMPLETE_FIELD") or d.acestep_complete_field,
            vocal_path=get("VOCAL_PATH") or d.vocal_path,
            acestep_lead_track=get("ACESTEP_LEAD_TRACK") or d.acestep_lead_track,
            acestep_backing_track=get("ACESTEP_BACKING_TRACK") or d.acestep_backing_track,
            separator_python=_path(get("SEPARATOR_PYTHON")),
            separator_model=get("SEPARATOR_MODEL") or d.separator_model,
            separator_model_dir=_path(get("SEPARATOR_MODEL_DIR")),
            separator_device=(get("SEPARATOR_DEVICE") or d.separator_device).lower(),
            engine=get("ENGINE") or d.engine,
            data_dir=_path(get("DATA_DIR")) or d.data_dir,
            workflows_dir=_path(get("WORKFLOWS_DIR")) or d.workflows_dir,
            job_timeout_s=_number(get("JOB_TIMEOUT_S"), d.job_timeout_s),
            startup_timeout_s=_number(get("STARTUP_TIMEOUT_S"), d.startup_timeout_s),
            vram_poll_s=_number(get("VRAM_POLL_S"), d.vram_poll_s),
            gpu_index=int(_number(get("GPU_INDEX"), d.gpu_index)),
            access_token=get("ACCESS_TOKEN") or None,
            minimax_api_key=get("MINIMAX_API_KEY") or None,
            minimax_url=(get("MINIMAX_URL") or d.minimax_url).rstrip("/"),
            minimax_model=get("MINIMAX_MODEL") or d.minimax_model,
            minimax_timeout_s=_number(get("MINIMAX_TIMEOUT_S"), d.minimax_timeout_s),
            help_enabled=_flag(get("HELP_ENABLED"), d.help_enabled),
            help_provider=(get("HELP_PROVIDER") or d.help_provider).lower(),
            help_url=(get("HELP_URL") or d.help_url).rstrip("/"),
            help_model=get("HELP_MODEL") or d.help_model,
            help_api_key=get("HELP_API_KEY") or None,
            help_device=(get("HELP_DEVICE") or d.help_device).lower(),
            help_timeout_s=_number(get("HELP_TIMEOUT_S"), d.help_timeout_s),
            help_context=int(_number(get("HELP_CONTEXT"), d.help_context)),
            help_max_steps=int(_number(get("HELP_MAX_STEPS"), d.help_max_steps)),
            help_wiki_dir=_path(get("HELP_WIKI_DIR")) or d.help_wiki_dir,
            help_wiki_url=(
                d.help_wiki_url if get("HELP_WIKI_URL") is None else (get("HELP_WIKI_URL") or None)
            ),
        )
