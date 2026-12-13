"""Stand-ins for the help assistant's language model, and a small made-up app to ask about.

The made-up app is a pottery kiln planner on purpose: nothing in the assistant may depend on what
HipHop Studio's wiki says or what its controls are called.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from hiphop_studio.guide.llm import LlmStatus
from hiphop_studio.guide.models import Anchor, Option, UiSnapshot

# ---- a wiki about something else --------------------------------------------------------------

KILN_WIKI: dict[str, str] = {
    "Home.md": (
        "# Kiln wiki\n\n## Where to start\n\n"
        "- [Firing](Firing.md)\n- [Glaze](Glaze.md)\n- [Troubleshooting](Troubleshooting.md)\n"
    ),
    "Firing.md": (
        "# Firing\n\nA **firing** heats the kiln along a schedule.\n\n"
        "## Slow or fast\n\nAlso called: gentle, careful, cracking, safe.\n\n"
        "The **Ramp speed** control sets how fast the kiln heats. A slow ramp is gentler on thick "
        "pieces and prevents cracks.\n\n"
        "| Ramp | Degrees per hour | Use for |\n| --- | --- | --- |\n"
        "| Slow | 50 | Thick pieces, bisque |\n| Normal | 100 | Most work |\n"
        "| Fast | 150 | Thin tiles |\n\n![the ramp control](images/ramp.png)\n\n"
        "## Peak temperature\n\nThe **Cone** setting picks the peak temperature. Cone 6 suits "
        "mid-range stoneware and is the usual choice for functional pots.\n"
    ),
    "Glaze.md": (
        "# Glaze\n\nGlaze is a glassy coating melted onto the clay.\n\n"
        "## Matte or glossy\n\nA longer **Hold time** at peak temperature gives a glossier "
        "surface; a short hold stays matte. See [Firing](Firing.md) for the ramp.\n"
    ),
    "_Sidebar.md": "**[Home](Home.md)**\n- [Firing](Firing.md)\n",
}


def write_wiki(folder: Path, pages: dict[str, str] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in (KILN_WIKI if pages is None else pages).items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def choice(id: str, label: str, *options: str, selected: str | None = None, **kw: Any) -> Anchor:
    opts = [Option(label=o, selected=o == selected) for o in options]
    return Anchor(
        id=id, label=label, kind=kw.pop("kind", "choice"), options=opts, value=selected, **kw
    )


def kiln_ui(**overrides: Any) -> UiSnapshot:
    anchors = [
        choice(
            "ramp",
            "Ramp speed",
            "Slow",
            "Normal",
            "Fast",
            selected="Normal",
            section="Schedule",
            purpose="How fast the kiln heats up.",
        ),
        choice(
            "cone",
            "Cone",
            "Cone 04",
            "Cone 6",
            "Cone 10",
            selected="Cone 6",
            kind="select",
            section="Schedule",
            purpose="The peak temperature of the firing.",
        ),
        Anchor(
            id="hold",
            label="Hold time",
            kind="slider",
            min=0,
            max=120,
            value="10",
            section="Schedule",
            purpose="Minutes at peak temperature.",
        ),
        Anchor(id="start", label="Start firing", kind="button", section="Schedule"),
        Anchor(id="step.glaze", label="Glaze", kind="nav", purpose="Plan the glaze."),
        Anchor(id="step.firing", label="Firing", kind="nav", value="current"),
    ]
    data = {"screen": "firing", "screen_label": "Firing", "facts": [], "anchors": anchors}
    data.update(overrides)
    return UiSnapshot(**data)


# ---- language models ----------------------------------------------------------------------------


class ScriptedLlm:
    """Answers with the replies it was given, in order, and remembers what it was asked."""

    provider = "scripted"
    model = "scripted-1b"

    def __init__(self, *replies: dict | Exception, status: LlmStatus | None = None) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []
        self._status = status or LlmStatus(True, True, "", [self.model])

    def chat_json(self, system: str, user: str, schema: dict, max_tokens: int = 1024) -> dict:
        self.calls.append(
            {"system": system, "user": user, "schema": schema, "max_tokens": max_tokens}
        )
        if not self.replies:
            raise AssertionError("the model was asked more often than the test expected")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def status(self) -> LlmStatus:
        return self._status


class ControlsLlm(ScriptedLlm):
    """A deterministic stand-in for browser smoke runs. It reads the CONTROLS block of the prompt,
    points at the controls that share a word with the question, and picks an option that is not on
    yet. It tests the plumbing end to end, not the quality of a real model."""

    model = "controls-fake"

    def __init__(self, pick: Callable[[str, str, dict], dict] | None = None) -> None:
        super().__init__()
        self.pick = pick

    @staticmethod
    def _words(text: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]{4,}", text.lower())}

    def chat_json(self, system: str, user: str, schema: dict, max_tokens: int = 1024) -> dict:
        self.calls.append({"system": system, "user": user, "schema": schema})
        if self.pick:
            return self.pick(system, user, schema)
        question = user.split("QUESTION\n", 1)[1].split("\n", 1)[0]
        lines = [ln for ln in user.split("CONTROLS", 1)[1].splitlines() if " | " in ln]
        rows = [[c.strip() for c in ln.split("|")] for ln in lines]
        rows = [(r + [""] * 5)[:5] for r in rows if len(r) >= 3]
        if "Steps already shown" in user:  # the second half of a tour, on the new screen
            buttons = [r for r in rows if r[1] == "button"]
            steps = [
                {
                    "target": r[0],
                    "action": "look",
                    "title": r[2],
                    "body": f"This is where you go on: {r[4]}",
                }
                for r in buttons[:1]
            ]
            return {"plan": "", "answer": "Next steps.", "tour": steps, "sources": []}
        wanted = self._words(question)
        steps: list[dict] = []
        for r in rows:
            if r[1] not in ("choice", "multi") or not wanted & self._words(" ".join(r[2:])):
                continue
            options = [o.strip() for o in r[3].split(":", 1)[-1].split("/")]
            fresh = [o for o in options if not o.endswith("*")]
            mentioned = [o for o in fresh if o.lower() in r[4].lower()]
            pick = (mentioned or fresh or [None])[0]
            if pick:
                steps.append(
                    {
                        "target": r[0],
                        "action": "choose",
                        "value": pick,
                        "title": r[2],
                        "body": f"Pick {pick}. {r[4]}",
                    }
                )
        navs = [
            r
            for r in rows
            if r[1] == "nav"
            and "YOU ARE HERE" not in r[3]
            and "LOCKED" not in r[3]
            and r[0] != "step.brief"
        ]
        if navs:
            steps.append(
                {
                    "target": navs[0][0],
                    "action": "click",
                    "title": f"Go to {navs[0][2]}",
                    "body": "The rest of the steps are on that screen.",
                }
            )
        ids = re.findall(r"^\[([^\]]+)\]", user, flags=re.M)
        return {"plan": "", "answer": "Here is a short tour.", "tour": steps, "sources": ids[:1]}


# ---- servers -----------------------------------------------------------------------------------


def make_ollama_app(
    reply: dict | str | None = None,
    models: tuple[str, ...] = ("m:1b",),
    reject_think: bool = False,
) -> FastAPI:
    """POST /api/chat and GET /api/tags as Ollama documents them."""
    app = FastAPI()
    state: dict[str, Any] = {"bodies": []}
    app.state.fake = state

    @app.post("/api/chat")
    async def chat(request: Request) -> JSONResponse:
        body = await request.json()
        state["bodies"].append(body)
        if reject_think and "think" in body:
            return JSONResponse({"error": "this model does not support thinking"}, 400)
        if body.get("model") not in models:
            return JSONResponse({"error": "model not found, try pulling it first"}, 404)
        content = reply if isinstance(reply, str) else json.dumps(reply or {"answer": "ok"})
        return JSONResponse(
            {"model": body["model"], "message": {"role": "assistant", "content": content}}
        )

    @app.get("/api/tags")
    async def tags() -> dict:
        return {"models": [{"name": m} for m in models]}

    return app


def make_openai_app(
    reply: dict | str | None = None,
    models: tuple[str, ...] = ("m",),
    api_key: str | None = None,
    reject_schema: bool = False,
) -> FastAPI:
    """POST /v1/chat/completions and GET /v1/models, optionally behind a bearer key."""
    app = FastAPI()
    state: dict[str, Any] = {"bodies": [], "auth": []}
    app.state.fake = state

    def denied(request: Request) -> bool:
        return api_key is not None and request.headers.get("authorization") != f"Bearer {api_key}"

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> JSONResponse:
        body = await request.json()
        state["bodies"].append(body)
        state["auth"].append(request.headers.get("authorization"))
        if denied(request):
            return JSONResponse({"error": "bad key"}, 401)
        if reject_schema and body.get("response_format", {}).get("type") == "json_schema":
            return JSONResponse({"error": "json_schema is not supported"}, 400)
        content = reply if isinstance(reply, str) else json.dumps(reply or {"answer": "ok"})
        return JSONResponse({"choices": [{"message": {"role": "assistant", "content": content}}]})

    @app.get("/v1/models")
    async def listing(request: Request) -> JSONResponse:
        if denied(request):
            return JSONResponse({"error": "bad key"}, 401)
        return JSONResponse({"data": [{"id": m} for m in models]})

    return app
