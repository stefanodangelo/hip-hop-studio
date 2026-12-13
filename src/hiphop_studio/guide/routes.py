"""REST routes of the help assistant, under /api/help."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .models import AskRequest, AskResponse
from .service import Busy, HelpService


def build_help_router(service: HelpService) -> APIRouter:
    router = APIRouter(prefix="/api/help")

    @router.get("/status")
    def status() -> dict[str, Any]:
        """Is help on, what does the wiki hold, and is the language model answering?"""
        return service.status()

    @router.post("/ask")
    def ask(req: AskRequest) -> AskResponse:
        if not service.settings.help_enabled:
            raise HTTPException(404, "Help is turned off (HHS_HELP_ENABLED=0 in .env).")
        try:
            return service.ask(req)
        except Busy as exc:
            raise HTTPException(429, str(exc)) from exc

    return router
