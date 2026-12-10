"""ComfyUI workflow templates: API-format JSON with {{placeholders}}, and a linter that checks a
template against the node schemas of the ComfyUI that will run it (GET /object_info)."""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import EngineError

_ANY = re.compile(r"\{\{\s*(\w+)\s*\}\}")
_WHOLE = re.compile(r"^\{\{\s*(\w+)\s*\}\}$")


class TemplateError(EngineError):
    pass


def load_template(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TemplateError(f"cannot read template {path}: {exc}") from exc
    if not isinstance(data, dict) or not all(
        isinstance(v, dict) and "class_type" in v for v in data.values()
    ):
        raise TemplateError(
            f"{path.name} is not API format (expected {{node_id: {{class_type, inputs}}}}). "
            "In ComfyUI use Workflow > Export (API)."
        )
    return data


def placeholders(obj: Any) -> set[str]:
    if isinstance(obj, str):
        return set(_ANY.findall(obj))
    if isinstance(obj, dict):
        return set().union(*(placeholders(v) for v in obj.values())) if obj else set()
    if isinstance(obj, list):
        return set().union(*(placeholders(v) for v in obj)) if obj else set()
    return set()


def bind(template: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    """Fill placeholders. A string that is exactly "{{name}}" becomes the typed value; a
    placeholder inside a longer string is substituted as text."""
    missing = sorted(placeholders(template) - params.keys())
    if missing:
        raise TemplateError(f"template needs values for: {', '.join(missing)}")

    def fill(obj: Any) -> Any:
        if isinstance(obj, str):
            whole = _WHOLE.match(obj)
            if whole:
                return params[whole.group(1)]
            return _ANY.sub(lambda m: str(params[m.group(1)]), obj)
        if isinstance(obj, dict):
            return {k: fill(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [fill(v) for v in obj]
        return obj

    return fill(copy.deepcopy(template))


@dataclass(frozen=True)
class LintIssue:
    node_id: str
    level: str  # "error" or "warn"
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] node {self.node_id}: {self.message}"


def _specs(info: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    inputs = info.get("input", {}) or {}
    return inputs.get("required", {}) or {}, inputs.get("optional", {}) or {}


def _combo_options(spec: Any) -> list[Any] | None:
    if not isinstance(spec, list) or not spec:
        return None
    if isinstance(spec[0], list):
        return spec[0]
    if spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
        options = spec[1].get("options")
        return options if isinstance(options, list) else None
    return None


def _is_link(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


def lint(template: dict[str, Any], object_info: dict[str, Any]) -> list[LintIssue]:
    issues: list[LintIssue] = []
    for node_id, node in template.items():
        cls = node["class_type"]
        info = object_info.get(cls)
        if info is None:
            issues.append(
                LintIssue(
                    node_id,
                    "error",
                    f"class_type {cls!r} is not installed (missing custom node, or ComfyUI too old)",
                )
            )
            continue
        required, optional = _specs(info)
        inputs = node.get("inputs", {})
        for name in required:
            if name not in inputs:
                issues.append(
                    LintIssue(node_id, "error", f"[{cls}] required input {name!r} missing")
                )
        for name, value in inputs.items():
            spec = required.get(name, optional.get(name))
            if spec is None:
                known = ", ".join(list(required) + list(optional))
                issues.append(
                    LintIssue(
                        node_id,
                        "warn",
                        f"[{cls}] unknown input {name!r}, ComfyUI ignores it (known: {known})",
                    )
                )
                continue
            if _is_link(value):
                src = template.get(value[0])
                if src is None:
                    issues.append(
                        LintIssue(
                            node_id, "error", f"input {name!r} links to missing node {value[0]}"
                        )
                    )
                    continue
                src_info = object_info.get(src["class_type"])
                outputs = (src_info or {}).get("output")
                if isinstance(outputs, list) and value[1] >= len(outputs):
                    issues.append(
                        LintIssue(
                            node_id,
                            "error",
                            f"input {name!r} uses output {value[1]} of node {value[0]}, "
                            f"which has only {len(outputs)}",
                        )
                    )
                continue
            if isinstance(value, str) and _ANY.search(value):
                continue
            options = _combo_options(spec)
            if options is not None and value not in options:
                shown = ", ".join(map(str, options[:8])) + (" ..." if len(options) > 8 else "")
                issues.append(
                    LintIssue(
                        node_id, "error", f"input {name!r} value {value!r} not in options: {shown}"
                    )
                )
    return sorted(issues, key=lambda i: (i.level != "error", i.node_id, i.message))
