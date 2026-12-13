"""`hhs` command line: doctor, comfy inspect/lint, spike run, serve, help, and the song commands
that talk to the running app (see `cli_remote`)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import httpx

from . import cli_remote
from .config import REPO_ROOT, Settings
from .engines import AceStepEngine, ComfyClient, ComfyEngine, EngineError
from .engines.process import ManagedProcess, acestep_process, comfy_process
from .engines.templates import lint, load_template
from .metrics import gpu_info, read_vram_used_mib
from .spike import Backend, default_jobs, run_spike, select_jobs

# Node classes worth dumping for building the missing ComfyUI templates.
INSPECT_KEYWORDS = ("acestep", "ace_step", "ace-step", "roformer", "audio", "lego", "repaint")


def _status(ok: bool) -> str:
    return "ok  " if ok else "FAIL"


def cmd_doctor(s: Settings) -> int:
    problems = 0

    def line(ok: bool, text: str) -> None:
        nonlocal problems
        problems += 0 if ok else 1
        print(f"[{_status(ok)}] {text}")

    gpu = gpu_info(s.gpu_index)
    line(
        bool(gpu),
        f"GPU: {gpu.get('name')} {gpu.get('memory_total_mib')} MiB"
        if gpu
        else "GPU: nvidia-smi not found",
    )
    line(shutil.which("ffmpeg") is not None, "ffmpeg on PATH (needed from R1 for mp3/wav export)")

    line(s.comfy_root is not None and s.comfy_root.is_dir(), f"HHS_COMFY_ROOT = {s.comfy_root}")
    if s.comfy_root:
        py = s.comfy_python_path()
        line(py.exists() or str(py) == sys.executable, f"ComfyUI python: {py}")
    line(
        s.acestep_root is not None and s.acestep_root.is_dir(),
        f"HHS_ACESTEP_ROOT = {s.acestep_root}",
    )

    if s.separator_python is None:
        print("      HHS_SEPARATOR_PYTHON unset: vocals are isolated with ACE-Step extract")
    else:
        found = s.separator_python.is_file() and _has_separator(s.separator_python)
        line(found, f"separator: {s.separator_python} with audio-separator, {s.separator_model}")

    comfy_up = _is_up(f"{s.comfy_url}/system_stats")
    print(
        f"      ComfyUI at {s.comfy_url}: {'running' if comfy_up else 'not running (spike can start it)'}"
    )
    if comfy_up:
        engine = ComfyEngine(ComfyClient(s.comfy_url), s)
        print(f"      {json.dumps(engine.describe())}")
        info = engine.client.object_info()
        ace = sorted(k for k in info if "acestep" in k.lower() or "ace_step" in k.lower())
        line(bool(ace), f"ACE-Step nodes in ComfyUI: {', '.join(ace) or 'none'}")
        for name, issues in engine.preflight().items():
            errors = [i for i in issues if i.level == "error"]
            line(
                not errors,
                f"template {name}: {len(errors)} errors, {len(issues) - len(errors)} warnings",
            )

    ace_up = _is_up(f"{s.acestep_url}/health")
    print(
        f"      ACE-Step API at {s.acestep_url}: {'running' if ace_up else 'not running (spike can start it)'}"
    )
    if ace_up:
        print(f"      {json.dumps(AceStepEngine(s).describe(), default=str)[:600]}")

    for job_type in ("generate", "repaint", "cover", "lego", "extract", "complete", "separate"):
        have = (s.workflows_dir / "comfy" / f"{job_type}.json").is_file()
        print(f"      ComfyUI template {job_type}.json: {'present' if have else 'missing'}")
    if not s.acestep_base_model:
        print("      HHS_ACESTEP_BASE_MODEL unset: extract/lego/complete need the base model")
    _doctor_help(s)
    return 1 if problems else 0


def _doctor_help(s: Settings) -> None:
    """The help assistant is optional, so nothing here counts as a failure."""
    if not s.help_enabled:
        print("      Help assistant: off (HHS_HELP_ENABLED=0)")
        return
    from .guide import HelpService

    service = HelpService(s)
    wiki = service.index()
    print(
        f"      Help wiki: {len(wiki.pages)} pages, {len(wiki.chunks)} sections in {s.help_wiki_dir}"
    )
    status = service.llm.status()
    where = f"{s.help_provider} at {s.help_url}, model {s.help_model}, device {s.help_device}"
    if not status.reachable:
        print(f"      Help model: not answering ({where}). Help falls back to wiki search.")
        print(f"      {status.detail}")
    elif status.model_present is False:
        print(f"      Help model: server is up but {status.detail}")
    else:
        print(f"      Help model: ready ({where})")


def cmd_help(s: Settings, args: argparse.Namespace) -> int:
    from .guide import Busy, HelpService
    from .guide.models import AskRequest, UiSnapshot

    service = HelpService(s)
    if args.help_cmd == "status":
        print(json.dumps(service.status(), indent=2))
        return 0
    ui = UiSnapshot()
    if args.ui:
        ui = UiSnapshot.model_validate_json(args.ui.read_text(encoding="utf-8"))
    try:
        res = service.ask(AskRequest(question=args.question, ui=ui))
    except Busy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"[{res.mode}] {res.answer}\n")
    for i, st in enumerate(res.tour, 1):
        what = f"{st.action} {st.value}" if st.value else st.action
        flags = " (already set)" if st.already else " (locked)" if st.locked else ""
        print(f"  {i}. {st.target}: {what}{flags}\n     {st.title}: {st.body}")
    for note in res.notes:
        print(f"  note: {note}")
    if res.continues_on:
        print(f"  the tour continues on: {res.continues_on}")
    for src in res.sources:
        print(f"  source: {src.title}{' > ' + src.heading if src.heading else ''} {src.url or ''}")
    print(f"\n{res.ms} ms, model {res.model or 'none'}")
    return 0


def _has_separator(python: Path) -> bool:
    done = subprocess.run(  # noqa: S603
        [str(python), "-c", "import audio_separator"], capture_output=True, check=False
    )
    return done.returncode == 0


def _is_up(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2.0).status_code == 200
    except httpx.HTTPError:
        return False


def _comfy_engine(s: Settings, manage: bool) -> tuple[ComfyEngine, ManagedProcess | None]:
    proc = comfy_process(s) if manage else None
    return ComfyEngine(ComfyClient(s.comfy_url), s), proc


def cmd_comfy_inspect(s: Settings, out: Path | None, manage: bool) -> int:
    engine, proc = _comfy_engine(s, manage)
    try:
        if proc:
            proc.start()
        info = engine.client.object_info()
    finally:
        if proc:
            proc.stop()
    picked = {
        k: v
        for k, v in info.items()
        if any(
            w in k.lower() or w in json.dumps(v.get("category", "")).lower()
            for w in INSPECT_KEYWORDS
        )
    }
    target = out or (s.data_dir / "comfy_nodes.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(picked, indent=2), encoding="utf-8")
    print(f"{len(picked)} audio-related node classes written to {target}")
    for name, node in sorted(picked.items()):
        req = ", ".join((node.get("input", {}).get("required") or {}).keys())
        print(f"  {name}: {req}")
    print("\nPaste this file (or the printout) back so the missing templates can be written.")
    return 0


def cmd_comfy_lint(s: Settings, files: list[Path], manage: bool) -> int:
    engine, proc = _comfy_engine(s, manage)
    try:
        if proc:
            proc.start()
        info = engine.client.object_info()
    finally:
        if proc:
            proc.stop()
    targets = files or sorted((s.workflows_dir / "comfy").glob("*.json"))
    errors = 0
    for path in targets:
        issues = lint(load_template(path), info)
        print(f"{path.name}: {'clean' if not issues else f'{len(issues)} issue(s)'}")
        for issue in issues:
            print(f"  {issue}")
            errors += issue.level == "error"
    return 1 if errors else 0


def cmd_spike(s: Settings, args: argparse.Namespace) -> int:
    backends: list[Backend] = []
    manage = not args.no_manage
    if args.backend in ("comfy", "both"):
        engine, proc = _comfy_engine(s, manage)
        backends.append(Backend(engine, proc))
    if args.backend in ("acestep", "both"):
        backends.append(Backend(AceStepEngine(s), acestep_process(s) if manage else None))

    jobs = select_jobs(default_jobs(args.bpm, args.duration), args.only)
    if not jobs:
        print("no jobs match --only", file=sys.stderr)
        return 2
    out_dir = args.out or (s.data_dir / "spike" / datetime.now().strftime("%Y%m%d-%H%M%S"))
    report = run_spike(
        backends,
        jobs,
        out_dir,
        lambda: read_vram_used_mib(s.gpu_index),
        gpu=gpu_info(s.gpu_index),
        interval=s.vram_poll_s,
        source=args.source,
    )
    _, md = report.write(out_dir)
    print("\n" + "\n".join(f"- {d}" for d in report.decisions))
    print(f"\nReport: {md}")
    return 0 if any(r.status == "ok" for r in report.results) else 1


def cmd_serve(s: Settings, host: str, port: int, lan: bool = False) -> int:
    import uvicorn

    from .access import lan_address, new_token
    from .api import create_app

    if not (REPO_ROOT / "web" / "dist" / "index.html").is_file():
        print("Web app not built yet: run `npm install && npm run build` in web/ (needs Node 18+).")
    if lan:
        host = "0.0.0.0"
        if not s.access_token:
            s = replace(s, access_token=new_token())
        ip = lan_address()
        print(f"On this PC:  http://localhost:{port}")
        if ip:
            print(f"On your phone (same Wi-Fi):  http://{ip}:{port}/?token={s.access_token}")
        else:
            print(
                f"No network address found. Use http://<this PC's address>:{port}/?token={s.access_token}"
            )
        print(
            "Windows may ask to allow Python through the firewall: allow it for private networks only."
        )
    else:
        print(f"Open http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}")
    uvicorn.run(create_app(s), host=host, port=port)
    return 0


def cmd_bench(s: Settings, subgenre: str, count: int) -> int:
    from .api import create_app
    from .bench import run_bench

    app = create_app(s)
    try:
        report = run_bench(
            app.state.store, app.state.service, subgenre, count, s.data_dir / "bench"
        )
    finally:
        app.state.jobs.close()
        app.state.manager.stop()
    print(f"\nListening sheet: {report}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hhs", description="HipHop Studio R0 tools")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="check setup and what is running")

    comfy = sub.add_parser("comfy", help="ComfyUI helpers")
    csub = comfy.add_subparsers(dest="comfy_cmd", required=True)
    ins = csub.add_parser("inspect", help="dump audio-related node schemas")
    ins.add_argument("--out", type=Path)
    ins.add_argument("--no-manage", action="store_true", help="use an already running ComfyUI")
    lt = csub.add_parser("lint", help="check templates against the running ComfyUI")
    lt.add_argument("files", nargs="*", type=Path)
    lt.add_argument("--no-manage", action="store_true")

    spike = sub.add_parser("spike", help="R0 engine spike")
    ssub = spike.add_subparsers(dest="spike_cmd", required=True)
    run = ssub.add_parser("run", help="run every job type once and write a report")
    run.add_argument("--backend", choices=["comfy", "acestep", "both"], default="both")
    run.add_argument("--only", nargs="*", help="job labels or types, e.g. generate lego")
    run.add_argument("--source", type=Path, help="use this audio instead of the generated beat")
    run.add_argument("--out", type=Path)
    run.add_argument("--bpm", type=int, default=140)
    run.add_argument("--duration", type=float, default=30.0)
    run.add_argument("--no-manage", action="store_true", help="do not start or stop engines")

    sketch = sub.add_parser("sketch", help="R1 beat sketchpad tools")
    ssub2 = sketch.add_subparsers(dest="sketch_cmd", required=True)
    bench = ssub2.add_parser("bench", help="make N takes of a subgenre preset to listen to")
    bench.add_argument("--subgenre", default="trap")
    bench.add_argument("--takes", type=int, default=10)

    helpp = sub.add_parser("help", help="the help assistant: ask the wiki a question")
    hsub = helpp.add_subparsers(dest="help_cmd", required=True)
    hsub.add_parser("status", help="wiki size and whether the help model is answering")
    ask = hsub.add_parser("ask", help="ask a question the way the Help button does")
    ask.add_argument("question")
    ask.add_argument(
        "--ui", type=Path, help="a saved screen snapshot (JSON) to get a tour for; else answer only"
    )

    serve = sub.add_parser("serve", help="run the app (backend and web)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8100)
    serve.add_argument(
        "--lan",
        action="store_true",
        help="also listen on the home network so a phone can open the app (needs a token)",
    )
    cli_remote.register(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd in cli_remote.COMMANDS:
        return cli_remote.run(args)
    s = Settings.from_env()
    try:
        if args.cmd == "doctor":
            return cmd_doctor(s)
        if args.cmd == "comfy" and args.comfy_cmd == "inspect":
            return cmd_comfy_inspect(s, args.out, not args.no_manage)
        if args.cmd == "comfy" and args.comfy_cmd == "lint":
            return cmd_comfy_lint(s, args.files, not args.no_manage)
        if args.cmd == "spike":
            return cmd_spike(s, args)
        if args.cmd == "sketch" and args.sketch_cmd == "bench":
            return cmd_bench(s, args.subgenre, args.takes)
        if args.cmd == "serve":
            return cmd_serve(s, args.host, args.port, args.lan)
        if args.cmd == "help":
            return cmd_help(s, args)
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
