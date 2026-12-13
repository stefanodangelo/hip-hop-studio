"""What a person, or Claude, does with a song, written once on top of `HhsClient`.

The `hhs` command line and the MCP server are both thin wrappers over these functions, so they
cannot drift apart. Nothing here touches a file in a song folder or an engine: every change goes
through the backend, which is the only writer of `song.json`.

Songs and takes travel as the plain dicts the API returns."""

from __future__ import annotations

import copy
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .client import HhsClient, HhsError

BUSY = ("queued", "running", "processing")
VOCAL_LAYERS = ("lead", "adlibs", "vocalisms")
LAYER_FIELDS = {
    "lead": {"on", "lyrics", "delivery", "same_as"},
    "adlibs": {"on", "cue", "density", "delivery", "same_as"},
    "vocalisms": {"on", "kind", "delivery", "same_as"},
}
EVENT_FIELDS = (
    "length_beats",
    "length_bars",
    "direction",
    "cutoff_hz",
    "keep_808",
    "riser_kind",
    "stems",
    "asset",
    "gain_db",
)


def invalid(message: str, hint: str = "") -> HhsError:
    return HhsError(message, "invalid", hint=hint)


# -- which song, which take ----------------------------------------------------------------------
def home_dir() -> Path:
    return Path(os.environ.get("HHS_HOME") or Path.home() / ".hhs")


def current_song() -> str | None:
    try:
        text = (home_dir() / "current").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def use_song(song_id: str) -> None:
    home_dir().mkdir(parents=True, exist_ok=True)
    (home_dir() / "current").write_text(song_id + "\n", encoding="utf-8")


def resolve_song(client: HhsClient, ref: str | None = None) -> str:
    """A song id from an id, a title, a part of either, or nothing (the current song)."""
    if not ref:
        cur = current_song()
        if cur:
            return cur
        songs = client.songs()
        if len(songs) == 1:
            return songs[0]["id"]
        raise invalid(
            "No song chosen.",
            "Pass a song, or pick one with `hhs song use <song>`; `hhs song list` shows them.",
        )
    songs = client.songs()
    for match in (
        [s for s in songs if s["id"] == ref],
        [s for s in songs if s["title"].lower() == ref.lower()],
        [s for s in songs if ref.lower() in s["id"].lower() or ref.lower() in s["title"].lower()],
    ):
        if len(match) == 1:
            return match[0]["id"]
        if len(match) > 1:
            names = ", ".join(f"{s['id']} ({s['title']})" for s in match[:6])
            raise invalid(f"{ref!r} matches several songs: {names}.")
    raise invalid(f"No song matches {ref!r}.", "`hhs song list` shows the songs.")


def find_take(
    song: dict[str, Any], ref: str | int | None = None, *, kind: str | None = None, ok: bool = True
) -> dict[str, Any]:
    """A take from its id (`t00000003`), its number (`3` or `#3`) or `latest`. With no ref the
    newest finished take of that kind."""
    takes = [t for t in song["takes"] if kind is None or t["kind"] == kind]
    text = "" if ref is None else str(ref).strip().lstrip("#").lower()
    if text in ("", "latest", "last"):
        pool = [t for t in takes if not ok or t["status"] == "ok"]
        if not pool:
            what = {"song": "song take", "sketch": "sketch take"}.get(kind or "", "take")
            raise invalid(
                f"This song has no finished {what} yet.",
                "Make one with `hhs gen song` (or `hhs gen beat`) and wait for it.",
            )
        return max(pool, key=lambda t: t["number"])
    for t in takes:
        if t["id"] == text or str(t["number"]) == text:
            if ok and t["status"] != "ok":
                raise HhsError(
                    f"Take {t['number']} is {t['status']}"
                    + (f": {t['error']}" if t.get("error") else "."),
                    "refused" if t["status"] in BUSY else "failed",
                )
            return t
    have = ", ".join(f"#{t['number']}" for t in takes) or "none"
    raise invalid(f"No take {ref!r} here (takes: {have}).")


# -- sections and bars ---------------------------------------------------------------------------
def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def label_sections(raw: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sections with bar ranges and a label: `hook` when it is the only one, `hook1`, `hook2`
    when the kind repeats. Anything in `aliases` also finds the section."""
    raw = list(raw)
    totals = Counter(s["kind"] for s in raw)
    seen: Counter[str] = Counter()
    out, bar = [], 1
    for s in raw:
        seen[s["kind"]] += 1
        n = seen[s["kind"]]
        label = s["kind"] if totals[s["kind"]] == 1 else f"{s['kind']}{n}"
        aliases = {_norm(label), f"{s['kind']}{n}", f"{s['kind']}#{n}", str(s.get("id", ""))}
        if s.get("name"):
            aliases.add(_norm(s["name"]))
        if totals[s["kind"]] == 1:
            aliases.add(s["kind"])
        out.append(
            {
                "id": s.get("id"),
                "label": label,
                "kind": s["kind"],
                "name": s.get("name", ""),
                "bars": s["bars"],
                "first_bar": bar,
                "last_bar": bar + s["bars"] - 1,
                "aliases": {a for a in aliases if a},
            }
        )
        bar += s["bars"]
    return out


def take_sections(song: dict[str, Any], take: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The sections as they are in a take's audio (the Studio can change them), else the song's."""
    raw = (take or {}).get("sections") or (take or {}).get("structure")
    return label_sections(raw or song["arrangement"]["sections"])


def parse_bars(text: str | int | tuple[int, int]) -> tuple[int, int]:
    if isinstance(text, tuple):
        return text
    if isinstance(text, int):
        return text, text
    m = re.fullmatch(r"\s*(\d+)\s*(?:(?:-|\.\.|to|:)\s*(\d+))?\s*", str(text))
    if not m:
        raise invalid(f"Bars should look like 33-40 or 33, not {text!r}.")
    start = int(m.group(1))
    end = int(m.group(2) or start)
    if end < start:
        raise invalid(f"Bars {start}-{end} run backwards.")
    return start, end


def find_section(sections: list[dict[str, Any]], ref: str) -> dict[str, Any]:
    key = _norm(ref) if not re.fullmatch(r"\w+#\d+", ref.strip().lower()) else ref.strip().lower()
    for s in sections:
        if key in s["aliases"] or _norm(ref) in s["aliases"]:
            return s
    have = ", ".join(f"{s['label']} (bars {s['first_bar']}-{s['last_bar']})" for s in sections)
    raise invalid(f"No section {ref!r}.", f"Sections: {have}.")


def resolve_selection(
    sections: list[dict[str, Any]],
    section: str | None = None,
    bars: str | int | tuple[int, int] | None = None,
) -> tuple[int, int]:
    """First and last bar of a section name or a bar range, never seconds."""
    if section and bars:
        raise invalid("Give a section or a bar range, not both.")
    total = sections[-1]["last_bar"] if sections else 0
    if section:
        s = find_section(sections, section)
        return s["first_bar"], s["last_bar"]
    if bars is None:
        raise invalid("Say where: a section (hook2) or bars (33-40).")
    start, end = parse_bars(bars)
    if start < 1 or (total and end > total):
        raise invalid(f"Bars {start}-{end} are outside the song (1-{total}).")
    return start, end


# -- summaries -----------------------------------------------------------------------------------
def take_summary(t: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": t["id"],
        "number": t["number"],
        "kind": t["kind"],
        "status": t["status"],
        "rating": t.get("rating"),
        "engine": t.get("engine"),
        "bars": t.get("bars"),
        "bpm": t.get("bpm"),
        "key": t.get("key"),
        "duration_s": t.get("duration_s"),
    }
    if t.get("error"):
        out["error"] = t["error"]
    if t.get("parent"):
        out["parent"] = t["parent"]
    edit = t.get("edit")
    if edit:
        out["edit"] = {
            k: edit[k] for k in ("label", "kind", "start_bar", "end_bar", "lanes") if k in edit
        }
    if t.get("lanes"):
        out["lanes"] = sorted(t["lanes"])
    if t.get("muted"):
        out["muted"] = t["muted"]
    if (t.get("analysis") or {}).get("sample", {}).get("practice_only"):
        out["practice_only"] = True
    return out


def _vocal_plan_text(section: dict[str, Any]) -> dict[str, Any]:
    v = section.get("vocals") or {}
    plan: dict[str, Any] = {}
    for layer in VOCAL_LAYERS:
        p = v.get(layer) or {}
        if p.get("on"):
            plan[layer] = {k: val for k, val in p.items() if k != "on" and val not in ("", None)}
    return plan


_EVENT_DETAIL = {
    "beat_stop": ("length_beats", "stems"),
    "drop_out": ("keep_808",),
    "only_808": ("length_bars",),
    "filter": ("length_bars", "direction", "cutoff_hz"),
    "riser": ("length_bars", "riser_kind"),
    "producer_tag": ("asset", "gain_db"),
}


def event_summary(e: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": e["id"], "type": e["type"], "bar": e["bar"]}
    if e.get("beat", 1) != 1:
        out["beat"] = e["beat"]
    for key in _EVENT_DETAIL.get(e["type"], ()):
        value = e.get(key)
        if value not in (None, False) and not (
            key == "stems" and sorted(value) == ["drums", "music"]
        ):
            out[key] = value
    return out


def song_summary(song: dict[str, Any], parts: Iterable[str] | None = None) -> dict[str, Any]:
    """The song in a size that fits a conversation. `parts` adds the heavy bits by name:
    `brief`, `takes`, `arrangement`, `lyrics`, `all`."""
    want = set(parts or ())
    if "all" in want:
        want = {"brief", "takes", "arrangement", "lyrics"}
    sections = label_sections(song["arrangement"]["sections"])
    brief = song["brief"]
    takes = song["takes"]
    out: dict[str, Any] = {
        "id": song["id"],
        "title": song["title"],
        "subgenre": brief["subgenre"],
        "bpm": brief["bpm"],
        "feel": brief["feel"],
        "key": f"{brief.get('key_root') or '?'} {brief['key_colour']}",
        "instruments": brief.get("instruments", []),
        "lead_instrument": brief.get("lead"),
        "vocal_layers": brief.get("vocals", {}).get("layers", []),
        "engine": brief.get("engine"),
        "sample_mode": brief.get("sample", {}).get("mode", "none"),
        "total_bars": sum(s["bars"] for s in sections),
        "sections": [
            {
                "label": s["label"],
                "kind": s["kind"],
                "name": s["name"] or None,
                "bars": s["bars"],
                "first_bar": s["first_bar"],
                "last_bar": s["last_bar"],
            }
            for s in sections
        ],
        "events": [event_summary(e) for e in song["arrangement"]["events"]],
        "take_counts": dict(Counter(t["status"] for t in takes)),
        "kept": [t["id"] for t in takes if t.get("rating") == "keep"],
        "updated_at": song["updated_at"],
        "release": song.get("release"),
    }
    recent = sorted(takes, key=lambda t: t["number"])[-8:]
    out["takes"] = [take_summary(t) for t in (takes if "takes" in want else recent)]
    if len(takes) > len(out["takes"]):
        out["takes_hidden"] = len(takes) - len(out["takes"])
    if "brief" in want:
        out["brief"] = brief
    if "arrangement" in want:
        out["arrangement"] = song["arrangement"]
    if "lyrics" in want:
        out["lyrics"] = lyrics_by_section(song)
    plan = {
        s["label"]: p
        for s, raw in zip(sections, song["arrangement"]["sections"], strict=True)
        if (p := _vocal_plan_text(raw))
    }
    if plan and "arrangement" not in want:
        out["vocal_plan"] = plan
    return out


def lyrics_by_section(song: dict[str, Any]) -> dict[str, str]:
    labelled = label_sections(song["arrangement"]["sections"])
    out = {}
    for lab, raw in zip(labelled, song["arrangement"]["sections"], strict=True):
        lead = (raw.get("vocals") or {}).get("lead") or {}
        if lead.get("lyrics", "").strip():
            out[lab["label"]] = lead["lyrics"]
    return out


def changed(
    before: dict[str, Any] | Iterable[str], after: dict[str, Any], note: str = ""
) -> dict[str, Any]:
    """What a change did: the takes it started, and the note to read."""
    ids = {t["id"] for t in before["takes"]} if isinstance(before, dict) else set(before)
    new = [take_summary(t) for t in after["takes"] if t["id"] not in ids]
    out: dict[str, Any] = {"song": after["id"], "updated_at": after["updated_at"]}
    if new:
        out["new_takes"] = new
        out["next"] = "Takes are being made: wait for them, then check and listen."
    if note:
        out["note"] = note
    return out


# -- waiting -------------------------------------------------------------------------------------
def busy_takes(song: dict[str, Any], watch: set[str] | None) -> list[dict[str, Any]]:
    return [t for t in song["takes"] if t["status"] in BUSY and (watch is None or t["id"] in watch)]


def wait_for_takes(
    client: HhsClient,
    song_id: str,
    take_ids: Iterable[str] | None = None,
    timeout_s: float = 600.0,
    poll_s: float = 2.0,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Wait until the watched takes (default: every take busy right now) are done. A timeout is
    not an error: it returns `done: false` and what is still running, to be waited on again."""
    song = client.song(song_id)
    watch = set(take_ids) if take_ids is not None else {t["id"] for t in busy_takes(song, None)}
    deadline = time.monotonic() + timeout_s
    while True:
        pending = busy_takes(song, watch)
        if on_progress:
            on_progress(wait_status(song, watch))
        if not pending or time.monotonic() >= deadline:
            return wait_result(song, watch, timed_out=bool(pending))
        sleep(poll_s)
        song = client.song(song_id)


def wait_status(song: dict[str, Any], watch: set[str]) -> dict[str, Any]:
    mine = [t for t in song["takes"] if t["id"] in watch]
    return {
        "total": len(mine),
        "finished": sum(t["status"] not in BUSY for t in mine),
        "statuses": {t["id"]: t["status"] for t in mine},
    }


def wait_result(song: dict[str, Any], watch: set[str], timed_out: bool = False) -> dict[str, Any]:
    mine = [t for t in song["takes"] if t["id"] in watch]
    failed = [take_summary(t) for t in mine if t["status"] == "failed"]
    out: dict[str, Any] = {
        "song": song["id"],
        "done": not timed_out,
        "ok": [take_summary(t) for t in mine if t["status"] == "ok"],
        "failed": failed,
        "pending": [take_summary(t) for t in mine if t["status"] in BUSY],
    }
    if timed_out:
        out["next"] = "Still running. Wait again, or check `engine status` if it takes too long."
    elif any(t["status"] == "ok" for t in mine):
        out["next"] = "Analyze the new takes, then hand them to the user to listen to and keep."
    return out


# -- brief and arrangement -----------------------------------------------------------------------
def patch_brief(client: HhsClient, song_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Change some Brief fields and keep the rest. Nested groups (`vocals`, `harmony`) merge."""
    song = client.song(song_id)
    brief = copy.deepcopy(song["brief"])
    for key, value in changes.items():
        if key not in brief:
            raise invalid(f"{key!r} is not a Brief field.", f"Fields: {', '.join(sorted(brief))}.")
        if key == "sample":
            raise invalid("The sample is set with the sample commands, not the Brief.")
        if isinstance(brief[key], dict) and isinstance(value, dict):
            brief[key].update(value)
        else:
            brief[key] = value
    if (
        "instruments" in changes
        and "lead" not in changes
        and brief.get("lead") not in (brief["instruments"] or [None])
    ):
        brief["lead"] = None  # the first instrument leads again
    return client.put_brief(song_id, brief)


def preview_prompt(
    client: HhsClient, song_id: str, changes: dict[str, Any] | None = None
) -> dict[str, Any]:
    brief = copy.deepcopy(client.song(song_id)["brief"])
    for key, value in (changes or {}).items():
        if isinstance(brief.get(key), dict) and isinstance(value, dict):
            brief[key].update(value)
        else:
            brief[key] = value
    return client.preview(brief)


def _arrangement(client: HhsClient, song_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    song = client.song(song_id)
    return song, copy.deepcopy(song["arrangement"])


def set_sections(
    client: HhsClient, song_id: str, sections: list[dict[str, Any]], keep_events: bool = True
) -> dict[str, Any]:
    """Replace the sections ({kind, bars, name?}). A section keeps its vocal plan when the same
    position keeps its kind; events stay unless `keep_events` is false."""
    song, arr = _arrangement(client, song_id)
    old = arr["sections"]
    new = []
    for i, s in enumerate(sections):
        if "kind" not in s or "bars" not in s:
            raise invalid(f"Section {i + 1} needs a kind and a number of bars.")
        item = {"kind": s["kind"], "bars": int(s["bars"]), "name": s.get("name", "")}
        if i < len(old) and old[i]["kind"] == item["kind"]:
            item["id"], item["vocals"] = old[i]["id"], old[i]["vocals"]
        new.append(item)
    arr["sections"] = new
    if not keep_events:
        arr["events"] = []
    return client.put_arrangement(song_id, arr)


def apply_template(
    client: HhsClient, song_id: str, template_id: str, keep_events: bool = False
) -> dict[str, Any]:
    templates = {t["id"]: t for t in client.meta()["arrangement"]["templates"]}
    if template_id not in templates:
        raise invalid(f"No template {template_id!r}.", f"Templates: {', '.join(templates)}.")
    sections = [
        {"kind": s["kind"], "bars": s["bars"]}
        for s in templates[template_id]["arrangement"]["sections"]
    ]
    return set_sections(client, song_id, sections, keep_events=keep_events)


def add_event(
    client: HhsClient,
    song_id: str,
    type: str,
    bar: int,
    beat: int = 1,
    **fields: Any,  # noqa: A002
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Add a bar event. Returns the saved song and the new event."""
    song, arr = _arrangement(client, song_id)
    event: dict[str, Any] = {"type": type, "bar": bar, "beat": beat}
    event.update({k: v for k, v in fields.items() if k in EVENT_FIELDS and v is not None})
    before = {e["id"] for e in arr["events"]}
    arr["events"].append(event)
    saved = client.put_arrangement(song_id, arr)
    created = [e for e in saved["arrangement"]["events"] if e["id"] not in before]
    return saved, created[0]


def remove_event(client: HhsClient, song_id: str, event_id: str) -> dict[str, Any]:
    song, arr = _arrangement(client, song_id)
    keep = [e for e in arr["events"] if e["id"] != event_id]
    if len(keep) == len(arr["events"]):
        have = ", ".join(e["id"] for e in arr["events"]) or "none"
        raise invalid(f"No event {event_id!r}.", f"Events: {have}.")
    arr["events"] = keep
    return client.put_arrangement(song_id, arr)


def set_level(client: HhsClient, song_id: str, lane: str, db: float) -> dict[str, Any]:
    song, arr = _arrangement(client, song_id)
    arr["levels"][lane] = db
    if not db:
        arr["levels"].pop(lane)
    return client.put_arrangement(song_id, arr)


def set_vocal_plan(
    client: HhsClient, song_id: str, section: str, layer: str, **fields: Any
) -> tuple[dict[str, Any], str]:
    """Set what a vocal layer does in one section. Setting words or cues turns the layer on there,
    and the layer is added to the Brief if it was missing. Returns the song and a note."""
    if layer not in LAYER_FIELDS:
        raise invalid(f"No vocal layer {layer!r}.", f"Layers: {', '.join(VOCAL_LAYERS)}.")
    fields = {k: v for k, v in fields.items() if v is not None}
    bad = set(fields) - LAYER_FIELDS[layer]
    if bad:
        raise invalid(
            f"{layer} has no {', '.join(sorted(bad))}.",
            f"It has: {', '.join(sorted(LAYER_FIELDS[layer]))}.",
        )
    song, arr = _arrangement(client, song_id)
    labelled = label_sections(arr["sections"])
    index = labelled.index(find_section(labelled, section))
    plan = arr["sections"][index]["vocals"][layer]
    plan.update(fields)
    if "on" not in fields:
        plan["on"] = True
    notes = []
    layers = list(song["brief"]["vocals"]["layers"])
    if plan["on"] and layer not in layers:
        layers = [x for x in VOCAL_LAYERS if x in layers or x == layer]
        client.put_brief(
            song_id, {**song["brief"], "vocals": {**song["brief"]["vocals"], "layers": layers}}
        )
        notes.append(f"added {layer} to the Brief's vocal layers")
    return client.put_arrangement(song_id, arr), "; ".join(notes)


# -- making and changing takes -------------------------------------------------------------------
def generate(
    client: HhsClient, song_id: str, what: str = "song", takes: int | None = None
) -> dict[str, Any]:
    before = client.song(song_id)
    if what == "song":
        after = client.generate_song(song_id, takes)
    elif what == "beat":
        after = client.generate(song_id, takes)
    else:
        raise invalid("Generate `song` (the arranged song) or `beat` (a 16-bar sketch).")
    return changed(before, after)


def edit_region(
    client: HhsClient,
    song_id: str,
    take_ref: str | None,
    *,
    preset: str | None = None,
    prompt: str = "",
    section: str | None = None,
    bars: str | None = None,
    lanes: list[str] | None = None,
    count: int = 2,
) -> dict[str, Any]:
    """A Studio edit: repaint some bars of a finished song take. The result is new takes; the
    take it was made from is untouched."""
    song = client.song(song_id)
    take = find_take(song, take_ref, kind="song")
    start, end = resolve_selection(take_sections(song, take), section, bars)
    body = {"preset": preset, "prompt": prompt, "start_bar": start, "end_bar": end, "count": count}
    if lanes:
        body["lanes"] = lanes
    after = client.edit(song_id, take["id"], body)
    out = changed(song, after, f"repaint of bars {start}-{end} on take {take['number']}")
    out["from_take"] = take["id"]
    return out


def copy_section(
    client: HhsClient,
    song_id: str,
    take_ref: str | None,
    *,
    source: str,
    target: str,
    lanes: list[str] | None = None,
) -> dict[str, Any]:
    """Copy the audio of one section or bar range to another place, with no AI, so a repeated
    hook matches exactly. `source` and `target` are sections or bars; the target starts there."""
    song = client.song(song_id)
    take = find_take(song, take_ref, kind="song")
    sections = take_sections(song, take)

    def span(ref: str) -> tuple[int, int]:
        try:
            return resolve_selection(sections, section=ref)
        except HhsError:
            return resolve_selection(sections, bars=ref)

    s0, s1 = span(source)
    t0, _ = span(target)
    body: dict[str, Any] = {"source_start": s0, "target_start": t0, "bars": s1 - s0 + 1}
    if lanes:
        body["lanes"] = lanes
    after = client.copy_section(song_id, take["id"], body)
    return changed(song, after, f"copied bars {s0}-{s1} to bar {t0} on take {take['number']}")


def make_vocals(
    client: HhsClient,
    song_id: str,
    take_ref: str | None,
    *,
    layer: str | None = None,
    preset: str | None = None,
    section: str | None = None,
    bars: str | None = None,
    count: int = 1,
) -> dict[str, Any]:
    """Make vocals from the plan: a layer for the whole song, or a Studio vocal preset on a
    selection. Needs the base model; the app says so if it is missing."""
    song = client.song(song_id)
    take = find_take(song, take_ref, kind="song")
    body: dict[str, Any] = {"layer": layer, "preset": preset, "count": count}
    if section or bars:
        start, end = resolve_selection(take_sections(song, take), section, bars)
        body.update(start_bar=start, end_bar=end)
    after = client.vocals(song_id, take["id"], body)
    return changed(song, after, f"vocals from the plan on take {take['number']}")


def clear_vocals(
    client: HhsClient,
    song_id: str,
    take_ref: str | None,
    layer: str,
    *,
    section: str | None = None,
    bars: str | None = None,
) -> dict[str, Any]:
    song = client.song(song_id)
    take = find_take(song, take_ref, kind="song")
    start, end = resolve_selection(take_sections(song, take), section, bars)
    after = client.vocals_clear(
        song_id, take["id"], {"layer": layer, "start_bar": start, "end_bar": end}
    )
    return changed(song, after, f"cleared {layer} in bars {start}-{end}")


def add_instrument(
    client: HhsClient,
    song_id: str,
    take_ref: str | None,
    instrument: str,
    *,
    section: str | None = None,
    bars: str | None = None,
    count: int = 1,
) -> dict[str, Any]:
    song = client.song(song_id)
    take = find_take(song, take_ref, kind="song")
    start, end = resolve_selection(take_sections(song, take), section, bars)
    body = {"instrument": instrument, "start_bar": start, "end_bar": end, "count": count}
    after = client.add_instrument(song_id, take["id"], body)
    return changed(song, after, f"{instrument} in bars {start}-{end}")


def beat_switch(
    client: HhsClient, song_id: str, take_ref: str | None, bar: int, **fields: Any
) -> dict[str, Any]:
    song = client.song(song_id)
    take = find_take(song, take_ref, kind="song")
    body = {"bar": bar, **{k: v for k, v in fields.items() if v is not None}}
    after = client.beat_switch(song_id, take["id"], body)
    return changed(song, after, f"beat switch at bar {bar}")


def rate_take(client: HhsClient, song_id: str, take_ref: str, rating: str | None) -> dict[str, Any]:
    song = client.song(song_id)
    take = find_take(song, take_ref, ok=False)
    after = client.rate(song_id, take["id"], rating)
    return {
        "song": song_id,
        "take": take_summary(next(t for t in after["takes"] if t["id"] == take["id"])),
    }


# -- looking at a take ---------------------------------------------------------------------------
def analyze(
    client: HhsClient, song_id: str, take_ref: str | None, detail: bool = False
) -> dict[str, Any]:
    song = client.song(song_id)
    take = find_take(song, take_ref)
    result = client.analysis(song_id, take["id"])
    if not detail:
        result = copy.deepcopy(result)
        for lane in result["levels"].values():
            lane.pop("bar_db", None)
        for key in ("grid", "render"):
            result.pop(key, None)
    result["findings_summary"] = (
        f"{len(result['findings'])} thing(s) to look at"
        if result["findings"]
        else "nothing flagged"
    )
    return result


def export_take(
    client: HhsClient,
    song_id: str,
    take_ref: str | None,
    fmt: str,
    dest_dir: Path,
    *,
    stems: bool = False,
) -> dict[str, Any]:
    """Write the mix (or a zip of the stems) of a take into `dest_dir`. A take made from an
    uploaded sample is marked practice-only in its name; that mark is the backend's, not ours."""
    song = client.song(song_id)
    take = find_take(song, take_ref)
    path = (
        client.stems(song_id, take["id"], dest_dir)
        if stems
        else client.export(song_id, take["id"], fmt, dest_dir)
    )
    return {"song": song_id, "take": take["id"], "file": str(path), "bytes": path.stat().st_size}


def overview_png(
    client: HhsClient, song_id: str, take_ref: str | None
) -> tuple[bytes, dict[str, Any]]:
    """The picture of a take (PNG bytes) and the take it shows."""
    from . import overview

    song = client.song(song_id)
    take = find_take(song, take_ref)
    report = client.analysis(song_id, take["id"])
    title = f"{song['title']}, take {take['number']}"
    return overview.render(report, title), take_summary(take)


def check_lyrics(
    client: HhsClient, song_id: str, texts: dict[str, str] | None = None
) -> dict[str, Any]:
    """Check the song's lead lyrics (or `texts`, a section label to text map) against the bars
    and the tempo."""
    from . import lyrics_check

    song = client.song(song_id)
    sections = label_sections(song["arrangement"]["sections"])
    lyrics = texts if texts is not None else lyrics_by_section(song)
    return lyrics_check.check_song(sections, lyrics, song["brief"]["bpm"])


OPTION_TOPICS = (
    "subgenres", "instruments", "brief", "vocals", "edits", "events", "templates", "sample",
    "export", "engine",
)  # fmt: skip


def options_digest(meta: dict[str, Any], topic: str | None = None) -> dict[str, Any]:
    """What can be chosen, from the backend's own `/api/meta`, trimmed to one topic. With no
    topic: the topics and what is switched on."""
    if topic is None:
        return {
            "topics": list(OPTION_TOPICS),
            "release": meta["release"],
            "features": meta["features"],
            "max_instruments": meta["max_instruments"],
            "hint": "Ask for one topic, for example `options edits`.",
        }
    v = meta["vocals"]
    arr = meta["arrangement"]
    if topic == "subgenres":
        return {"subgenres": [x["id"] for x in meta["subgenres"]], "presets": meta["presets"]}
    if topic == "instruments":
        return {"max": meta["max_instruments"], "instruments": meta["instruments"]}
    if topic == "brief":
        return {
            "options": meta["options"],
            "key_roots": meta["key_roots"],
            "harmony": meta["harmony"],
        }
    if topic == "vocals":
        return {
            "available": v["available"],
            "why_not": v["why"],
            "voices": [x["id"] for x in v["voices"]],
            "layers": [x["id"] for x in v["layers"]],
            "lead_delivery": [x["id"] for x in v["lead_delivery"]],
            "adlib_density": [x["id"] for x in v["adlib_density"]],
            "adlib_delivery": [x["id"] for x in v["adlib_delivery"]],
            "vocalism_kind": [x["id"] for x in v["vocalism_kind"]],
            "vocalism_delivery": [x["id"] for x in v["vocalism_delivery"]],
            "max_bars": v["max_bars"],
        }
    if topic == "edits":
        return {
            "presets": meta["studio"]["presets"],
            "max_region_bars": meta["studio"]["max_region_bars"],
        }
    if topic == "events":
        return {"events": arr["events"], "stop_lengths": arr["stop_lengths"], "lanes": arr["lanes"]}
    if topic == "templates":
        return {
            "section_kinds": arr["section_kinds"],
            "max_total_bars": arr["max_total_bars"],
            "templates": [
                {
                    "id": t["id"],
                    "label": t["label"],
                    "sections": [f"{x['kind']}:{x['bars']}" for x in t["arrangement"]["sections"]],
                }
                for t in arr["templates"]
            ],
        }
    if topic == "sample":
        return {k: v for k, v in meta["sample"].items() if k != "key_roots"}
    if topic == "export":
        return {"formats": meta["export_formats"]}
    if topic == "engine":
        return {
            "engine": meta["engine"],
            "separation": meta["separation"],
            "minimax": meta["minimax"],
        }
    raise invalid(f"No options topic {topic!r}.", f"Topics: {', '.join(OPTION_TOPICS)}.")
