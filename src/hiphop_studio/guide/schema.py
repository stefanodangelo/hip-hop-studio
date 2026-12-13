"""The JSON shape the model must answer in, rebuilt for every question.

The ``target`` of a tour step is an enum of the control ids on the screen right now, and
``sources`` an enum of the wiki excerpts in the prompt. With constrained decoding the model
cannot name a control that is not there; the validator in ``tour.py`` still checks everything,
because not every server enforces schemas the same way.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

ACTIONS = ("look", "click", "choose", "set")
SHAPES = ("circle", "box", "arrow")


def build_schema(
    anchor_ids: Sequence[str], chunk_ids: Sequence[str], max_steps: int
) -> dict[str, Any]:
    properties: dict[str, Any] = {
        # a short plan first: small models pick better controls when they say why before choosing
        "plan": {"type": "string"},
        "answer": {"type": "string"},
    }
    required = ["plan", "answer"]
    if anchor_ids and max_steps > 0:
        properties["tour"] = {
            "type": "array",
            "maxItems": max_steps,
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": list(dict.fromkeys(anchor_ids))},
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "value": {"type": "string"},
                    "shape": {"type": "string", "enum": list(SHAPES)},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["target", "action", "title", "body"],
            },
        }
        required.append("tour")
    if chunk_ids:
        properties["sources"] = {
            "type": "array",
            "maxItems": 4,
            "items": {"type": "string", "enum": list(dict.fromkeys(chunk_ids))},
        }
        required.append("sources")
    return {"type": "object", "properties": properties, "required": required}
