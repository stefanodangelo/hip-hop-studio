"""What each release switches on. The Brief stores every input from R1, but inputs for later
releases are refused until their release ships."""

from __future__ import annotations

RELEASE = "R1"

FEATURES = {
    "vocals": False,  # R4
    "sample": False,  # R5
    "minimax": False,  # R6
    "arrangement": False,  # R2
    "studio": False,  # R3
}

AVAILABLE_FROM = {"vocals": "R4", "sample": "R5", "minimax": "R6"}


def unsupported(brief) -> list[str]:  # noqa: ANN001 - avoids a circular import
    problems: list[str] = []
    if brief.vocals.layers and not FEATURES["vocals"]:
        problems.append("Vocals arrive in R4. Leave the vocal layers empty for now.")
    if brief.sample.mode != "none" and not FEATURES["sample"]:
        problems.append("Samples arrive in R5. Set Sample to none for now.")
    if brief.engine == "minimax" and not FEATURES["minimax"]:
        problems.append("MiniMax drafts arrive in R6. Use ACE-Step for now.")
    return problems
