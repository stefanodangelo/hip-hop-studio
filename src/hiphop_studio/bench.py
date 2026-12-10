"""R1 acceptance helper: make N takes for a subgenre preset and list them for listening.

R1 is done when a trap and a boom bap brief each give a usable take, and ten trap takes show no
"Mario" or music-box drift. Drift is a judgement by ear. This run does the counting and the
mechanical part: a key check per take, and a sheet to write your verdicts on."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from .phrases import SUBGENRE_LABELS
from .projects import ProjectStore, Song
from .prompt import preset_brief
from .sketch import SketchService


def run_bench(
    store: ProjectStore,
    service: SketchService,
    subgenre: str,
    count: int,
    out_dir: Path,
    log: Callable[[str], None] = print,
    poll_s: float = 2.0,
    timeout_s: float = 3600.0,
) -> Path:
    song = store.create(f"Bench {SUBGENRE_LABELS[subgenre]}", preset_brief(subgenre))
    remaining = count
    deadline = time.monotonic() + timeout_s
    while remaining > 0:
        batch = min(4, remaining)
        service.generate(song.id, batch)
        remaining -= batch
        while any(
            t.status in ("queued", "running", "processing") for t in store.load(song.id).takes
        ):
            if time.monotonic() > deadline:
                raise TimeoutError("bench timed out")
            time.sleep(poll_s)
        done = sum(t.status == "ok" for t in store.load(song.id).takes)
        log(f"{done}/{count} takes done")
    final = store.load(song.id)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / f"bench-{subgenre}.md"
    report.write_text(render(final, store), encoding="utf-8")
    return report


def render(song: Song, store: ProjectStore) -> str:
    ok = [t for t in song.takes if t.status == "ok"]
    drift = [t for t in ok if (t.analysis or {}).get("key_check", {}).get("verdict") == "drift"]
    lines = [
        f"# R1 bench: {song.title}",
        "",
        f"Caption: `{song.takes[0].caption if song.takes else ''}`",
        "",
        f"{len(ok)} of {len(song.takes)} takes made; the key check flags {len(drift)} as drifting "
        "from the requested minor/major. The key check is rough: your ears decide.",
        "",
        "| Take | Seed | Key check | Seconds | File | Usable? | Mario / music-box? |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for t in song.takes:
        check = (t.analysis or {}).get("key_check", {})
        what = check.get("message", t.error or t.status)
        path = store.resolve_file(song.id, t.file) if t.file else ""
        lines.append(
            f"| {t.number} | {t.seed} | {what} | {'' if t.seconds is None else round(t.seconds)} "
            f"| `{path}` | | |"
        )
    lines += [
        "",
        "Done when: at least one usable take, and no Mario or music-box drift in ten takes.",
    ]
    return "\n".join(lines) + "\n"
