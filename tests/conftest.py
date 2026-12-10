from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hiphop_studio.config import REPO_ROOT, Settings
from hiphop_studio.engines import AceStepEngine, ComfyClient, ComfyEngine

from .fakes import make_acestep_app, make_comfy_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return dataclasses.replace(
        Settings(),
        data_dir=tmp_path / "data",
        workflows_dir=REPO_ROOT / "workflows",
        acestep_base_model="acestep-v15-base",
        acestep_turbo_model="acestep-v15-turbo",
        comfy_base_checkpoint=None,
        job_timeout_s=10,
    )


@pytest.fixture
def comfy_app():
    return make_comfy_app()


@pytest.fixture
def comfy_engine(comfy_app, settings):
    client = ComfyClient("http://testserver", http=TestClient(comfy_app), poll_s=0.0)
    return ComfyEngine(client, settings)


@pytest.fixture
def ace_app():
    return make_acestep_app()


@pytest.fixture
def ace_engine(ace_app, settings):
    return AceStepEngine(settings, http=TestClient(ace_app), poll_s=0.0)


@pytest.fixture
def minimax_settings(settings: Settings) -> Settings:
    return dataclasses.replace(settings, minimax_api_key="test-key")
