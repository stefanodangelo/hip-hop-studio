"""`hhs` commands that talk to the running app: make a song, look at it, change it.

These need `hhs serve` running (or HHS_URL pointing at it). Every command takes `--json` for
the plain data; without it you get a short readable summary. Exit codes:

    0 done        1 the app failed   2 bad request (nothing was changed)   3 app not reachable
    4 a take failed   5 refused (a busy take, a limit)   6 still running after --timeout
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import ops
from .client import DEFAULT_URL, HhsClient, HhsError, env_connection

EXIT_PENDING = 6
LIST_KEYS = {"instruments", "hats", "layers", "vocals.layers"}
COMMANDS = {
    "status", "engine", "options", "song", "brief", "template", "sections", "event", "level",
    "gen", "wait", "takes", "edit", "copy", "switch", "vocals", "instrument", "sample",
    "analyze", "overview", "lyrics", "export",
}  # fmt: skip


# -- parsing helpers -----------------------------------------------------------------------------
def parse_value(key: str, text: str) -> Any:
    """`140` is a number, `true` a bool, `[..]` and `{..}` JSON, `a,b` a list for list fields,
    anything else text."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    if key in LIST_KEYS or "," in text and key.split(".")[-1] in LIST_KEYS:
        return [x.strip() for x in text.split(",") if x.strip()]
    return text


def parse_assignments(pairs: list[str]) -> dict[str, Any]:
    """`bpm=140 vocals.voice=deep_male instruments=piano,cello` → a nested dict."""
    out: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ops.invalid(f"{pair!r} should look like field=value.")
        key, text = pair.split("=", 1)
        value = parse_value(key.strip(), text.strip())
        node = out
        *path, last = key.strip().split(".")
        for part in path:
            node = node.setdefault(part, {})
        node[last] = value
    return out


def parse_sections(text: str) -> list[dict[str, Any]]:
    """`intro:4,verse:16,hook:8,verse:16:Second verse` → sections."""
    out = []
    for item in [x for x in text.split(",") if x.strip()]:
        parts = [p.strip() for p in item.split(":")]
        if len(parts) < 2 or not parts[1].isdigit():
            raise ops.invalid(f"{item!r} should look like kind:bars, e.g. verse:16.")
        out.append(
            {"kind": parts[0], "bars": int(parts[1]), "name": parts[2] if len(parts) > 2 else ""}
        )
    return out


def read_text(value: str) -> str:
    """`@file` reads a file, `-` reads stdin, anything else is the text itself."""
    if value == "-":
        return sys.stdin.read()
    if value.startswith("@"):
        try:
            return Path(value[1:]).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            raise ops.invalid(f"Cannot read {value[1:]}: {exc.strerror}.") from exc
    return value.replace("\\n", "\n")


# -- output --------------------------------------------------------------------------------------
def show(data: Any, args: argparse.Namespace, text: str | None = None) -> None:
    if getattr(args, "json", False) or text is None:
        print(json.dumps(data, indent=None if getattr(args, "json", False) else 2, default=str))
    else:
        print(text)


def take_line(t: dict[str, Any]) -> str:
    bits = [f"#{t['number']}", t["kind"], t["status"]]
    if t.get("rating"):
        bits.append(t["rating"])
    if t.get("bars"):
        bits.append(f"{t['bars']} bars")
    if t.get("edit", {}).get("label"):
        bits.append(f"edit: {t['edit']['label']}")
    if t.get("parent"):
        bits.append(f"from {t['parent']}")
    if t.get("error"):
        bits.append(f"error: {t['error']}")
    return "  ".join(bits) + f"   [{t['id']}]"


def song_text(s: dict[str, Any]) -> str:
    lines = [
        f"{s['title']}  ({s['id']})",
        f"{s['subgenre']}, {s['bpm']} bpm, {s['feel']}, {s['key']}; {s['total_bars']} bars",
    ]
    if s["instruments"]:
        lines.append(f"instruments: {', '.join(s['instruments'])}")
    lines.append(
        "sections: "
        + ", ".join(f"{x['label']} {x['first_bar']}-{x['last_bar']}" for x in s["sections"])
    )
    for e in s["events"]:
        lines.append(f"event {e['id']}: {e['type']} at bar {e['bar']}")
    for label, plan in s.get("vocal_plan", {}).items():
        lines.append(f"vocals {label}: {', '.join(plan)}")
    lines.append(
        f"takes: {s['take_counts'] or 'none'}" + (f", kept {s['kept']}" if s["kept"] else "")
    )
    lines.extend("  " + take_line(t) for t in s["takes"])
    return "\n".join(lines)


def changed_text(c: dict[str, Any]) -> str:
    lines = [c.get("note") or "done"]
    lines.extend("  new take " + take_line(t) for t in c.get("new_takes", []))
    if c.get("next"):
        lines.append(c["next"] + " (`hhs wait`)")
    return "\n".join(lines)


def analysis_text(r: dict[str, Any]) -> str:
    mix = r["levels"]["mix"]
    lines = [
        f"take #{r['number']}: {r['bars']} bars, {r['bpm']} bpm, {r.get('key') or 'key ?'}, "
        f"{r['duration_s']}s; mix {mix['rms_db']} dB rms, peak {mix['peak_db']} dB",
    ]
    for name, lane in r["levels"].get("lane", {}).items():
        lines.append(f"  {lane.get('label', name):<10} {lane['rms_db']:>6} dB rms")
    for s in r["sections"]:
        lines.append(
            f"  {s['name'] or s['kind']:<10} bars {s['first_bar']}-{s['last_bar']}: {s['level_db']} dB"
        )
    for e in r["events"]:
        lines.append(
            f"  event {e['label']} at bar {e['bar']}: {e['status']}"
            + (f" ({e['note']})" if e.get("note") else "")
        )
    lines.extend(f"  ! {f}" for f in r["findings"])
    lines.append(r["note"])
    return "\n".join(lines)


def wait_text(r: dict[str, Any]) -> str:
    lines = [
        f"{len(r['ok'])} ok, {len(r['failed'])} failed, {len(r['pending'])} still running"
        + ("" if r["done"] else " (timed out)")
    ]
    lines.extend("  " + take_line(t) for t in r["ok"] + r["failed"] + r["pending"])
    if r.get("next"):
        lines.append(r["next"])
    return "\n".join(lines)


# -- the commands --------------------------------------------------------------------------------
def _song(client: HhsClient, args: argparse.Namespace) -> str:
    return ops.resolve_song(client, getattr(args, "song", None))


def cmd_status(client: HhsClient, args: argparse.Namespace) -> int:
    health = client.health()
    engines = client.engines()
    out: dict[str, Any] = {"app": health, "engines": engines, "url": client.url}
    cur = None
    try:
        cur = ops.resolve_song(client, getattr(args, "song", None))
        song = client.song(cur)
        out["song"] = {
            "id": cur,
            "title": song["title"],
            "busy": [ops.take_summary(t) for t in ops.busy_takes(song, None)],
        }
    except HhsError:
        pass
    text = f"HipHop Studio is running at {client.url}"
    if cur:
        text += f"\ncurrent song: {out['song']['title']} ({cur}); {len(out['song']['busy'])} take(s) busy"
    show(out, args, text)
    return 0


def cmd_engine(client: HhsClient, args: argparse.Namespace) -> int:
    data = client.engine_start() if args.engine_cmd == "start" else client.engine_stop()
    show(data, args, f"engine {args.engine_cmd}: {data.get('state', data)}")
    return 0


def cmd_options(client: HhsClient, args: argparse.Namespace) -> int:
    data = ops.options_digest(client.meta(), args.topic)
    show(data, args)
    return 0


def cmd_song(client: HhsClient, args: argparse.Namespace) -> int:
    sub = args.song_cmd
    if sub == "new":
        song = client.create_song(args.title, args.subgenre)
        if args.template:
            song = ops.apply_template(client, song["id"], args.template)
        ops.use_song(song["id"])
        data = ops.song_summary(song)
        show(data, args, "created and selected\n" + song_text(data))
    elif sub == "list":
        songs = client.songs()
        cur = ops.current_song()
        text = (
            "\n".join(f"{'*' if s['id'] == cur else ' '} {s['id']}  {s['title']}" for s in songs)
            or "no songs yet: `hhs song new TITLE`"
        )
        show(songs, args, text)
    elif sub == "use":
        sid = ops.resolve_song(client, args.ref)
        ops.use_song(sid)
        show({"current": sid}, args, f"current song: {sid}")
    elif sub == "show":
        sid = _song(client, args)
        parts = [p for p in ("brief", "takes", "arrangement", "lyrics") if getattr(args, p)]
        data = ops.song_summary(client.song(sid), parts + (["all"] if args.all else []))
        show(data, args, song_text(data))
    elif sub == "rename":
        sid = _song(client, args)
        data = ops.song_summary(client.rename_song(sid, args.title))
        show(data, args, f"renamed to {data['title']}")
    elif sub == "delete":
        sid = _song(client, args)
        if not args.yes:
            raise ops.invalid("This deletes the song and all its takes.", "Add --yes to do it.")
        client.delete_song(sid)
        show({"deleted": sid}, args, f"deleted {sid}")
    return 0


def cmd_brief(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    if args.brief_cmd == "show":
        show(client.song(sid)["brief"], args)
    elif args.brief_cmd == "set":
        song = ops.patch_brief(client, sid, parse_assignments(args.fields))
        show(song["brief"], args, "brief saved")
    else:
        changes = parse_assignments(args.fields) if args.fields else None
        data = ops.preview_prompt(client, sid, changes)
        show(data, args)
    return 0


def cmd_template(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    song = ops.apply_template(client, sid, args.name, keep_events=args.keep_events)
    data = ops.song_summary(song)
    show(data, args, "template applied\n" + song_text(data))
    return 0


def cmd_sections(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    if args.sections_cmd == "show":
        data = ops.song_summary(client.song(sid))["sections"]
        show(
            data,
            args,
            "\n".join(f"{x['label']}: bars {x['first_bar']}-{x['last_bar']}" for x in data),
        )
    else:
        song = ops.set_sections(
            client, sid, parse_sections(args.spec), keep_events=not args.drop_events
        )
        data = ops.song_summary(song)
        show(data, args, "sections saved\n" + song_text(data))
    return 0


def cmd_event(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    if args.event_cmd == "add":
        fields = {
            "length_beats": args.length_beats,
            "length_bars": args.length_bars,
            "direction": args.direction,
            "cutoff_hz": args.cutoff_hz,
            "keep_808": True if args.keep_808 else None,
            "riser_kind": args.riser_kind,
            "asset": args.asset,
            "gain_db": args.gain_db,
        }
        _, event = ops.add_event(client, sid, args.type, args.bar, args.beat, **fields)
        show(ops.event_summary(event), args, f"event {event['id']}: {args.type} at bar {args.bar}")
    else:
        ops.remove_event(client, sid, args.id)
        show({"removed": args.id}, args, f"removed {args.id}")
    return 0


def cmd_level(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    song = ops.set_level(client, sid, args.lane, args.db)
    show(song["arrangement"]["levels"], args, f"{args.lane} level {args.db} dB")
    return 0


def cmd_gen(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    return _after(client, sid, ops.generate(client, sid, args.what, args.takes), args)


def finish_wait(
    client: HhsClient, sid: str, started: dict[str, Any], args: argparse.Namespace
) -> int:
    ids = [t["id"] for t in started.get("new_takes", [])]
    return do_wait(client, sid, ids or None, getattr(args, "timeout", 900.0), args)


def do_wait(
    client: HhsClient, sid: str, ids: list[str] | None, timeout: float, args: argparse.Namespace
) -> int:
    result = ops.wait_for_takes(client, sid, ids, timeout_s=timeout)
    show(result, args, wait_text(result))
    if result["failed"]:
        return 4
    return 0 if result["done"] else EXIT_PENDING


def cmd_wait(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    return do_wait(client, sid, args.take or None, args.timeout, args)


def cmd_takes(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    sub = args.takes_cmd
    if sub == "list":
        takes = [ops.take_summary(t) for t in client.song(sid)["takes"]]
        show(takes, args, "\n".join(take_line(t) for t in takes) or "no takes yet")
    elif sub in ("discard", "clear"):
        data = ops.rate_take(client, sid, args.take, "discard" if sub == "discard" else None)
        show(data, args, take_line(data["take"]))
    elif sub == "keep":  # the only way to keep a take: yours, not Claude's
        data = ops.rate_take(client, sid, args.take, "keep")
        show(data, args, take_line(data["take"]))
    elif sub == "delete":
        song = client.song(sid)
        take = ops.find_take(song, args.take, ok=False)
        if not args.yes:
            raise ops.invalid("This deletes the take and its audio.", "Add --yes to do it.")
        client.delete_take(sid, take["id"])
        show({"deleted": take["id"]}, args, f"deleted take #{take['number']}")
    return 0


def _after(client: HhsClient, sid: str, data: dict[str, Any], args: argparse.Namespace) -> int:
    waiting = getattr(args, "wait", False)
    if not (waiting and getattr(args, "json", False)):  # --json prints one document, the last
        show(data, args, changed_text(data))
    return finish_wait(client, sid, data, args) if waiting else 0


def cmd_edit(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    data = ops.edit_region(
        client, sid, args.take, preset=args.preset, prompt=args.prompt or "",
        section=args.section, bars=args.bars, lanes=args.lanes, count=args.count,
    )  # fmt: skip
    return _after(client, sid, data, args)


def cmd_copy(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    data = ops.copy_section(
        client, sid, args.take, source=args.source, target=args.target, lanes=args.lanes
    )
    return _after(client, sid, data, args)


def cmd_switch(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    data = ops.beat_switch(
        client, sid, args.take, args.bar, subgenre=args.subgenre, bpm=args.bpm, feel=args.feel,
        key_root=args.key_root, key_colour=args.key_colour, notes=args.notes, takes=args.count,
    )  # fmt: skip
    return _after(client, sid, data, args)


def cmd_vocals(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    sub = args.vocals_cmd
    if sub == "plan":
        fields = {
            "lyrics": read_text(args.lyrics) if args.lyrics is not None else None,
            "cue": args.cue,
            "density": args.density,
            "delivery": args.delivery,
            "kind": args.kind,
            "on": False if args.off else None,
        }
        song, note = ops.set_vocal_plan(client, sid, args.section, args.layer, **fields)
        data = ops.song_summary(song)
        show({**data, "note": note}, args, (note + "\n" if note else "") + song_text(data))
        return 0
    if sub == "gen":
        data = ops.make_vocals(
            client, sid, args.take, layer=args.layer, preset=args.preset, section=args.section,
            bars=args.bars, count=args.count,
        )  # fmt: skip
    else:
        data = ops.clear_vocals(
            client, sid, args.take, args.layer, section=args.section, bars=args.bars
        )
    return _after(client, sid, data, args)


def cmd_instrument(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    data = ops.add_instrument(
        client, sid, args.take, args.name, section=args.section, bars=args.bars, count=args.count
    )
    return _after(client, sid, data, args)


def cmd_sample(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    sub = args.sample_cmd
    if sub == "show":
        data = client.sample(sid)
    elif sub == "select":
        data = client.sample_select(sid, args.file)
    elif sub == "config":
        data = client.sample_config(sid, parse_assignments(args.fields))
    elif sub == "generate":
        data = client.sample_generate(sid, args.description, args.count)
    else:
        data = client.sample_clear(sid)
    show(data, args)
    return 0


def cmd_analyze(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    data = ops.analyze(client, sid, args.take, detail=args.detail)
    show(data, args, analysis_text(data))
    return 0


def cmd_overview(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    png, take = ops.overview_png(client, sid, args.take)
    out = Path(args.out or f"overview-{sid}-take{take['number']}.png").expanduser()
    out.write_bytes(png)
    show({"file": str(out), "take": take}, args, f"wrote {out}")
    return 0


def cmd_lyrics(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    if args.lyrics_cmd == "show":
        data = ops.lyrics_by_section(client.song(sid))
        show(data, args, "\n\n".join(f"[{k}]\n{v}" for k, v in data.items()) or "no lyrics yet")
        return 0
    texts = {}
    if args.file:
        texts = parse_lyrics_file(read_text("@" + args.file))
    data = ops.check_lyrics(client, sid, texts or None)
    lines = []
    for r in data["sections"]:
        lines.append(
            f"{r['section']}: {r['syllables']} syllables over {r['bars']} bars ({r['per_bar']} a bar)"
        )
        lines.extend(f"  ! {f}" for f in r["findings"])
    show(data, args, "\n".join(lines) + "\n" + data["note"] if lines else "no lyrics to check")
    return 0


def parse_lyrics_file(text: str) -> dict[str, str]:
    """A file with `[verse1]` lines before each section's words."""
    out: dict[str, list[str]] = {}
    label = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            label = s[1:-1].strip().lower().replace(" ", "")
            out[label] = []
        elif label:
            out[label].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def cmd_export(client: HhsClient, args: argparse.Namespace) -> int:
    sid = _song(client, args)
    dest = Path(args.out or ".").expanduser()
    data = ops.export_take(client, sid, args.take, args.format, dest, stems=args.stems)
    show(data, args, f"wrote {data['file']}")
    return 0


HANDLERS = {
    "status": cmd_status, "engine": cmd_engine, "options": cmd_options, "song": cmd_song,
    "brief": cmd_brief, "template": cmd_template, "sections": cmd_sections, "event": cmd_event,
    "level": cmd_level, "gen": cmd_gen, "wait": cmd_wait, "takes": cmd_takes, "edit": cmd_edit,
    "copy": cmd_copy, "switch": cmd_switch, "vocals": cmd_vocals, "instrument": cmd_instrument,
    "sample": cmd_sample, "analyze": cmd_analyze, "overview": cmd_overview, "lyrics": cmd_lyrics,
    "export": cmd_export,
}  # fmt: skip


def make_client(url: str, token: str | None) -> HhsClient:
    return HhsClient(url, token)


def run(args: argparse.Namespace) -> int:
    env_url, env_token = env_connection()
    client = make_client(
        getattr(args, "url", None) or env_url, getattr(args, "token", None) or env_token
    )
    try:
        return HANDLERS[args.cmd](client, args)
    except HhsError as exc:
        if getattr(args, "json", False):
            print(
                json.dumps({"error": str(exc), "kind": exc.kind, "hint": exc.hint or None}),
                file=sys.stderr,
            )
        else:
            print(f"error: {exc}" + (f"\nhint: {exc.hint}" if exc.hint else ""), file=sys.stderr)
        return exc.exit_code


# -- the parser ----------------------------------------------------------------------------------
def _common() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="print plain JSON"
    )
    p.add_argument("--url", default=argparse.SUPPRESS, help=f"the app (default {DEFAULT_URL})")
    p.add_argument("--token", default=argparse.SUPPRESS, help="access token (or HHS_ACCESS_TOKEN)")
    p.add_argument("--song", default=argparse.SUPPRESS, help="song id or title (default: current)")
    return p


def _wait_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--wait", action="store_true", help="wait for the new takes to finish")
    p.add_argument("--timeout", type=float, default=900.0, help="seconds to wait (default 900)")


def _region(p: argparse.ArgumentParser) -> None:
    p.add_argument("--section", help="a section: hook, verse2, intro...")
    p.add_argument("--bars", help="bars, such as 33-40")
    p.add_argument("--take", help="a take number or id (default: the latest finished song take)")
    _wait_flags(p)


def register(sub: argparse._SubParsersAction) -> None:  # noqa: SLF001
    """Add the commands to `hhs`'s parser."""
    common = _common()

    def add(name: str, help: str, **kw: Any) -> argparse.ArgumentParser:  # noqa: A002
        return sub.add_parser(name, help=help, parents=[common], **kw)

    def leaf(group: argparse._SubParsersAction, name: str, help: str) -> argparse.ArgumentParser:  # noqa: A002
        return group.add_parser(name, help=help, parents=[common])

    add("status", "is the app up, and what is busy")

    eng = add("engine", "start or stop the music engine")
    engs = eng.add_subparsers(dest="engine_cmd", required=True)
    leaf(engs, "start", "start it")
    leaf(engs, "stop", "stop it")

    opt = add("options", "what can be chosen: subgenres, instruments, edits, ...")
    opt.add_argument("topic", nargs="?", choices=ops.OPTION_TOPICS)

    song = add("song", "make, list, pick and look at songs")
    ss = song.add_subparsers(dest="song_cmd", required=True)
    p = leaf(ss, "new", "start a song (and make it the current one)")
    p.add_argument("title")
    p.add_argument("--subgenre", default="trap")
    p.add_argument("--template", help="standard_64, short_32 or loop_16")
    leaf(ss, "list", "the songs")
    p = leaf(ss, "use", "make a song the current one")
    p.add_argument("ref", help="id or title")
    p = leaf(ss, "show", "one song: brief, sections, vocals plan, takes")
    p.add_argument("--brief", action="store_true")
    p.add_argument("--takes", action="store_true", help="all takes, not the last eight")
    p.add_argument("--arrangement", action="store_true")
    p.add_argument("--lyrics", action="store_true")
    p.add_argument("--all", action="store_true")
    p = leaf(ss, "rename", "rename the song")
    p.add_argument("title")
    p = leaf(ss, "delete", "delete the song (you, not Claude)")
    p.add_argument("--yes", action="store_true")

    brief = add("brief", "the song's brief: tempo, feel, key, instruments, vocals")
    bs = brief.add_subparsers(dest="brief_cmd", required=True)
    leaf(bs, "show", "the brief")
    p = leaf(
        bs, "set", "change fields, e.g. bpm=140 instruments=piano,cello vocals.voice=deep_male"
    )
    p.add_argument("fields", nargs="+", metavar="field=value")
    p = leaf(bs, "preview", "the prompt the engine would get, with optional changes")
    p.add_argument("fields", nargs="*", metavar="field=value")

    p = add("template", "replace the sections with a template")
    p.add_argument("name", choices=["standard_64", "short_32", "loop_16"])
    p.add_argument("--keep-events", action="store_true")

    sec = add("sections", "the song's sections")
    ss = sec.add_subparsers(dest="sections_cmd", required=True)
    leaf(ss, "show", "sections with their bars")
    p = leaf(ss, "set", "replace them: intro:4,verse:16,hook:8")
    p.add_argument("spec")
    p.add_argument("--drop-events", action="store_true")

    ev = add("event", "arrangement events: beat stop, drop out, riser...")
    es = ev.add_subparsers(dest="event_cmd", required=True)
    p = leaf(es, "add", "add an event")
    p.add_argument("type")
    p.add_argument("--bar", type=int, required=True)
    p.add_argument("--beat", type=int, default=1)
    p.add_argument("--length-beats", type=int)
    p.add_argument("--length-bars", type=int)
    p.add_argument("--direction")
    p.add_argument("--cutoff-hz", type=int)
    p.add_argument("--keep-808", action="store_true")
    p.add_argument("--riser-kind")
    p.add_argument("--asset")
    p.add_argument("--gain-db", type=float)
    p = leaf(es, "rm", "remove an event by id")
    p.add_argument("id")

    p = add("level", "set a lane's level in dB (0 clears it)")
    p.add_argument("lane")
    p.add_argument("db", type=float)

    p = add("gen", "make takes: `song` (the arranged song) or `beat` (a 16-bar sketch)")
    p.add_argument("what", choices=["song", "beat"])
    p.add_argument("--takes", type=int)
    _wait_flags(p)

    p = add("wait", "wait for takes to finish (exit 6 if still running)")
    p.add_argument("--take", action="append", help="a take id; repeat. Default: everything busy")
    p.add_argument("--timeout", type=float, default=900.0)

    tk = add("takes", "list, discard, keep or delete takes")
    ts = tk.add_subparsers(dest="takes_cmd", required=True)
    leaf(ts, "list", "the takes")
    for name, text in (
        ("discard", "mark a take as not wanted"),
        ("clear", "remove its rating"),
        ("keep", "keep a take (this is yours to decide)"),
        ("delete", "delete a take and its audio"),
    ):
        p = leaf(ts, name, text)
        p.add_argument("take")
        if name == "delete":
            p.add_argument("--yes", action="store_true")

    p = add("edit", "repaint part of a song take with a Studio preset (makes new takes)")
    p.add_argument("preset", help="e.g. harder_drums, hat_rolls, fill_into_hook, free_text")
    p.add_argument("--prompt", help="what to ask for (free_text)")
    p.add_argument("--lanes", nargs="+")
    p.add_argument("--count", type=int, default=2)
    _region(p)

    p = add("copy", "copy a section's audio to another place, with no AI")
    p.add_argument("--from", dest="source", required=True, help="section or bars")
    p.add_argument("--to", dest="target", required=True, help="section or bar to start at")
    p.add_argument("--lanes", nargs="+")
    p.add_argument("--take")
    _wait_flags(p)

    p = add("switch", "a beat switch at a bar")
    p.add_argument("--bar", type=int, required=True)
    p.add_argument("--subgenre")
    p.add_argument("--bpm", type=int)
    p.add_argument("--feel")
    p.add_argument("--key-root")
    p.add_argument("--key-colour")
    p.add_argument("--notes")
    p.add_argument("--count", type=int)
    p.add_argument("--take")
    _wait_flags(p)

    vox = add("vocals", "vocals plan and generation")
    vs = vox.add_subparsers(dest="vocals_cmd", required=True)
    p = leaf(vs, "plan", "what a layer does in a section (lyrics: text, @file, or -)")
    p.add_argument("section")
    p.add_argument("layer", choices=ops.VOCAL_LAYERS)
    p.add_argument("--lyrics")
    p.add_argument("--cue")
    p.add_argument("--density")
    p.add_argument("--delivery")
    p.add_argument("--kind")
    p.add_argument("--off", action="store_true")
    p = leaf(vs, "gen", "make vocals from the plan (a layer), or a preset on bars")
    p.add_argument("--layer", choices=ops.VOCAL_LAYERS)
    p.add_argument("--preset")
    p.add_argument("--count", type=int, default=1)
    _region(p)
    p = leaf(vs, "clear", "remove a vocal layer from bars")
    p.add_argument("layer", choices=ops.VOCAL_LAYERS)
    _region(p)

    p = add("instrument", "add an instrument to bars of a song take")
    p.add_argument("name")
    p.add_argument("--count", type=int, default=1)
    _region(p)

    sm = add("sample", "the sample the song is built on")
    ss = sm.add_subparsers(dest="sample_cmd", required=True)
    leaf(ss, "show", "the sample state")
    p = leaf(ss, "select", "use a file from the sample library")
    p.add_argument("file")
    p = leaf(ss, "config", "loop, time, key...: field=value")
    p.add_argument("fields", nargs="+", metavar="field=value")
    p = leaf(ss, "generate", "make a sample from a description")
    p.add_argument("description")
    p.add_argument("--count", type=int, default=1)
    leaf(ss, "clear", "remove the sample")

    p = add("analyze", "measure a take: levels by bar and lane, events, seams, findings")
    p.add_argument("--take")
    p.add_argument("--detail", action="store_true", help="include the per-bar numbers")
    p = add("overview", "draw a take as a PNG: lanes by bars, sections, events")
    p.add_argument("--take")
    p.add_argument("--out")

    ly = add("lyrics", "show or check the lead lyrics against the bars and tempo")
    ls = ly.add_subparsers(dest="lyrics_cmd", required=True)
    leaf(ls, "show", "the lyrics by section")
    p = leaf(ls, "check", "syllables per bar and per second")
    p.add_argument("--file", help="a file with [verse1] headings, instead of the song's lyrics")

    p = add("export", "write the mix, or the stems, of a take to a folder")
    p.add_argument("--take")
    p.add_argument("--format", default="wav")
    p.add_argument("--stems", action="store_true")
    p.add_argument("--out", help="folder (default: here)")
