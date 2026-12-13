"""The HipHop Studio MCP server: lets Claude Code work on your songs through the running app.

Run it with `hhs-mcp` (stdio). It is a client of the app, like the web page and the `hhs`
commands: it never touches a song folder or an engine, and the app stays the only writer.

What it leaves to you, on purpose: keeping a take, deleting a take or a song, and bringing in
files from outside. Claude measures and suggests; you listen and decide.

    pip install "hiphop-studio[mcp]"    # the SDK and Pillow, for the overview picture
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import anyio
from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import ops
from .client import HhsClient, HhsError, env_connection
from .config import Settings

INSTRUCTIONS = """\
HipHop Studio makes hip-hop songs with AI engines on the user's own machine. These tools drive \
the running app: the user has its web page open and hears the result there.

How to work
- A song has a Brief (tempo, feel, key, instruments, vocals), an arrangement (sections, events, \
vocal plan) and takes (audio versions). Changing the Brief or arrangement makes no audio; \
`generate` makes takes.
- Takes are made in the background and take minutes. After `generate`, `edit_region`, \
`copy_section`, `generate_vocals`, `add_instrument` or `beat_switch`, call `wait_for_takes`; if it \
says done=false, call it again. Never assume a take exists before it is `ok`.
- Edits never change a take: they make new takes (with a `parent`). Compare with `analyze_take`.
- Name places by section (`hook`, `verse2`, `intro`) or bars (`33-40`), never by seconds. \
`get_song` lists the labels. Sections with a repeated kind are numbered (verse1, verse2).
- You cannot hear. `analyze_take` and `render_overview` are measurements (level by bar and lane, \
whether events landed, seams, silence). Report them as measurements, and say what only the user \
can judge by ear. Do not call a take good or bad from the numbers.
- The user decides what to keep. You can `discard_take` (a flag, reversible), nothing more. \
Never delete takes or songs; there is no tool for it.
- Lyrics: write them as one line per bar (or per two bars) in `plan_vocals`, then run \
`check_lyrics` and fix lines that are flagged before spending a generation. Vocals need the \
vocal model: if `generate_vocals` says it is not ready, say so, and do not retry.
- Change one thing at a time and say what you changed and why. Ask before spending many \
generations (`takes` above 2).
- `options` tells you what can be chosen (ids of instruments, edit presets, event types). Do not \
invent ids.
- Samples the user uploaded are practice-only and cannot be released; say so if you export one.
- Errors say what to do. `unreachable` means the app is not running: tell the user to start it \
(`hhs serve`).
"""

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
CHANGE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
SAME = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
MAKE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

Song = Annotated[str | None, Field(description="Song id or title. Omit for the current song.")]
TakeRef = Annotated[
    str | None,
    Field(description="A take number (3 or #3) or id. Omit for the newest finished song take."),
]
Section = Annotated[str | None, Field(description="A section label: hook, verse2, intro...")]
Bars = Annotated[str | None, Field(description="A bar range such as 33-40, or one bar.")]

server = MCPServer("hhs", instructions=INSTRUCTIONS)
_client: HhsClient | None = None


def make_client(url: str, token: str | None) -> HhsClient:
    return HhsClient(url, token, timeout=120.0)


def client() -> HhsClient:
    global _client  # noqa: PLW0603
    if _client is None:
        _client = make_client(*env_connection())
    return _client


def export_dir() -> Path:
    env = os.environ.get("HHS_MCP_EXPORT_DIR")
    return Path(env).expanduser() if env else Settings.from_env().data_dir / "exports"


def fail(exc: Exception) -> ToolError:
    if isinstance(exc, HhsError):
        text = f"{exc} [{exc.kind}]" + (f" Next: {exc.hint}" if exc.hint else "")
        return ToolError(text)
    return ToolError(str(exc))


def tool(
    title: str,
    annotations: ToolAnnotations,
    name: str | None = None,
    structured_output: bool | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a sync function as a tool: run it in a thread, turn the app's errors into
    messages Claude can act on."""

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        async def run(*args: Any, **kwargs: Any) -> Any:
            try:
                return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
            except ToolError:
                raise
            except (HhsError, ops.HhsError, ValueError, RuntimeError) as exc:
                raise fail(exc) from exc

        server.tool(
            name=name or fn.__name__,
            title=title,
            annotations=annotations,
            structured_output=structured_output,
        )(run)
        return fn

    return decorate


def _sid(song: str | None) -> str:
    return ops.resolve_song(client(), song)


# -- looking ---------------------------------------------------------------------------------------
@tool("App status", READ)
def status() -> dict[str, Any]:
    """Is HipHop Studio running, which engine is up, and which takes of the current song are
    still being made."""
    c = client()
    out: dict[str, Any] = {"url": c.url, "app": c.health(), "engines": c.engines()}
    try:
        sid = ops.resolve_song(c, None)
        song = c.song(sid)
        out["current_song"] = {
            "id": sid,
            "title": song["title"],
            "busy_takes": [ops.take_summary(t) for t in ops.busy_takes(song, None)],
        }
    except HhsError:
        out["current_song"] = None
    return out


@tool("What can be chosen", READ)
def options(
    topic: Annotated[
        str | None,
        Field(description=f"One of: {', '.join(ops.OPTION_TOPICS)}. Omit to list the topics."),
    ] = None,
) -> dict[str, Any]:
    """The ids you may use: subgenres, instruments, brief options, vocal voices and layers,
    Studio edit presets, arrangement events, templates, sample options, export formats."""
    return ops.options_digest(client().meta(), topic)


@tool("List songs", READ)
def list_songs() -> dict[str, Any]:
    """All songs, and which one is current."""
    return {"current": ops.current_song(), "songs": client().songs()}


@tool("Get a song", READ)
def get_song(
    song: Song = None,
    include: Annotated[
        list[str] | None,
        Field(
            description="More detail: any of brief, takes (all, not the last 8), arrangement, lyrics."
        ),
    ] = None,
) -> dict[str, Any]:
    """The song in a short form: tempo and key, sections with bar ranges and labels, events,
    the vocal plan, and the latest takes with their status. Ask for more with `include`."""
    return ops.song_summary(client().song(_sid(song)), include)


@tool("Measure a take", READ)
def analyze_take(
    song: Song = None,
    take: TakeRef = None,
    detail: Annotated[bool, Field(description="Include the level of every bar.")] = False,
) -> dict[str, Any]:
    """Measure a finished take: loudness by lane and section, whether each arrangement event
    (beat stop, drop out, filter, riser...) actually happened in the audio, seams around edits,
    clipping and unexpected silence. These are measurements, not judgements: nothing here says
    how it sounds."""
    return ops.analyze(client(), _sid(song), take, detail)


@tool("Picture of a take", READ, structured_output=False)
def render_overview(song: Song = None, take: TakeRef = None) -> list[Any]:
    """A picture of a take: lanes by bars with loudness as colour, the sections along the top
    and the arrangement events marked green (landed), orange (did not land) or grey (could not be
    checked). Use it to see the shape of the song and compare takes."""
    png, summary = ops.overview_png(client(), _sid(song), take)
    return [Image(data=png, format="png"), json.dumps(summary)]


@tool("Check lyrics against bars", READ)
def check_lyrics(
    song: Song = None,
    lyrics: Annotated[
        dict[str, str] | None,
        Field(
            description="Section label to text, to check words before saving them. Omit to check the saved lyrics."
        ),
    ] = None,
) -> dict[str, Any]:
    """Syllables per bar and per second for each section's lead lyrics, against the tempo: too
    dense, too sparse, uneven lines. An estimate from the text; it cannot tell how it sounds."""
    return ops.check_lyrics(client(), _sid(song), lyrics)


@tool("Preview the engine prompt", READ)
def preview_prompt(
    song: Song = None,
    changes: Annotated[
        dict[str, Any] | None, Field(description="Brief fields to try, not saved.")
    ] = None,
) -> dict[str, Any]:
    """The prompt the engine would receive for the Brief, optionally with changes tried on top.
    Nothing is saved."""
    return ops.preview_prompt(client(), _sid(song), changes)


@server.tool(
    name="wait_for_takes",
    title="Wait for takes",
    annotations=READ,
)
async def wait_for_takes(
    ctx: Context,
    song: Song = None,
    take_ids: Annotated[
        list[str] | None,
        Field(description="Take ids to wait for. Omit to wait for every busy take."),
    ] = None,
    timeout_s: Annotated[
        int, Field(ge=1, le=600, description="How long to wait in this call.")
    ] = 100,
) -> dict[str, Any]:
    """Wait until takes that are being made finish. Returns `done: true` with the ok and failed
    takes, or `done: false` after the timeout with what is still running: then call it again.
    Generation takes minutes; this is how you find out it finished."""
    c = client()
    try:
        sid = await anyio.to_thread.run_sync(ops.resolve_song, c, song)
        current = await anyio.to_thread.run_sync(c.song, sid)
        watch = set(take_ids) if take_ids else {t["id"] for t in ops.busy_takes(current, None)}
        deadline = time.monotonic() + timeout_s
        while True:
            state = ops.wait_status(current, watch)
            pending = ops.busy_takes(current, watch)
            await ctx.report_progress(
                state["finished"],
                state["total"] or None,
                f"{state['finished']} of {state['total']} takes done",
            )
            if not pending or time.monotonic() >= deadline:
                return ops.wait_result(current, watch, timed_out=bool(pending))
            await asyncio.sleep(2.0)
            current = await anyio.to_thread.run_sync(c.song, sid)
    except HhsError as exc:
        raise fail(exc) from exc


# -- songs, brief, arrangement (no audio is made) ----------------------------------------------------
@tool("Create a song", MAKE)
def create_song(
    title: str,
    subgenre: Annotated[
        str, Field(description="See options(subgenres), e.g. trap, boom_bap.")
    ] = "trap",
    template: Annotated[
        str | None,
        Field(description="standard_64, short_32 or loop_16. Omit for the default sections."),
    ] = None,
) -> dict[str, Any]:
    """Start a new song from a subgenre preset and make it the current song."""
    c = client()
    song = c.create_song(title, subgenre)
    if template:
        song = ops.apply_template(c, song["id"], template)
    ops.use_song(song["id"])
    return ops.song_summary(song)


@tool("Switch current song", SAME)
def use_song(song: str) -> dict[str, Any]:
    """Make a song the current one, so other tools can leave `song` out."""
    sid = ops.resolve_song(client(), song)
    ops.use_song(sid)
    return {"current": sid}


@tool("Rename a song", SAME)
def rename_song(title: str, song: Song = None) -> dict[str, Any]:
    """Change the song's title."""
    return ops.song_summary(client().rename_song(_sid(song), title))


@tool("Change the Brief", SAME)
def set_brief(
    changes: Annotated[
        dict[str, Any],
        Field(
            description="Fields to change; the rest stay. For example {'bpm': 142, 'instruments': "
            "['piano','cello'], 'vocals': {'voice': 'deep_male'}}. See options(brief)."
        ),
    ],
    song: Song = None,
) -> dict[str, Any]:
    """Change some Brief fields (tempo, feel, key, swing, drums, 808, instruments, lead,
    vocals, harmony, notes, takes). Nested groups merge. No audio is made."""
    saved = ops.patch_brief(client(), _sid(song), changes)
    return ops.song_summary(saved, ["brief"])


@tool("Apply a section template", CHANGE)
def apply_template(
    name: Annotated[str, Field(description="standard_64, short_32 or loop_16.")],
    song: Song = None,
    keep_events: bool = False,
) -> dict[str, Any]:
    """Replace the sections with a template. Vocal plans and events are reset unless kept."""
    return ops.song_summary(ops.apply_template(client(), _sid(song), name, keep_events))


@tool("Set the sections", CHANGE)
def set_sections(
    sections: Annotated[
        list[dict[str, Any]],
        Field(description="In order: {kind: intro|verse|hook|bridge|outro, bars: 1-64, name?}."),
    ],
    song: Song = None,
    drop_events: bool = False,
) -> dict[str, Any]:
    """Replace the whole section list. A section keeps its vocal plan if the same position keeps
    its kind. Events stay unless `drop_events`."""
    saved = ops.set_sections(client(), _sid(song), sections, keep_events=not drop_events)
    return ops.song_summary(saved)


@tool("Add an arrangement event", CHANGE)
def add_event(
    type: Annotated[
        str, Field(description="beat_stop, drop_out, only_808, filter, riser, producer_tag.")
    ],  # noqa: A002
    bar: int,
    beat: int = 1,
    length_beats: int | None = None,
    length_bars: int | None = None,
    direction: str | None = None,
    cutoff_hz: int | None = None,
    keep_808: bool | None = None,
    riser_kind: str | None = None,
    song: Song = None,
) -> dict[str, Any]:
    """Add an event to the arrangement (a beat stop, a drop out, a filter sweep, a riser).
    It happens at the next generation of the song. See options(events) for what each takes."""
    saved, event = ops.add_event(
        client(), _sid(song), type, bar, beat, length_beats=length_beats, length_bars=length_bars,
        direction=direction, cutoff_hz=cutoff_hz, keep_808=keep_808, riser_kind=riser_kind,
    )  # fmt: skip
    return {"event": ops.event_summary(event), "events": ops.song_summary(saved)["events"]}


@tool("Remove an arrangement event", SAME)
def remove_event(event_id: str, song: Song = None) -> dict[str, Any]:
    """Remove an event by its id (from get_song)."""
    saved = ops.remove_event(client(), _sid(song), event_id)
    return {"events": ops.song_summary(saved)["events"]}


@tool("Set a lane level", SAME)
def set_level(
    lane: str,
    db: Annotated[float, Field(ge=-24, le=12, description="Gain in dB; 0 clears it.")],
    song: Song = None,
) -> dict[str, Any]:
    """Set the level of a lane (drums, bass, music, vocals...) for the next generation."""
    saved = ops.set_level(client(), _sid(song), lane, db)
    return {"levels": saved["arrangement"]["levels"]}


@tool("Plan vocals for a section", SAME)
def plan_vocals(
    section: Annotated[str, Field(description="A section label: verse1, hook...")],
    layer: Annotated[str, Field(description="lead, adlibs or vocalisms.")],
    lyrics: Annotated[
        str | None,
        Field(
            description="Lead only: the words, one line per bar or per two bars, \\n between lines."
        ),
    ] = None,
    cue: Annotated[
        str | None, Field(description="Ad-libs only: what to say, e.g. 'yeah, uh'.")
    ] = None,
    density: str | None = None,
    delivery: str | None = None,
    kind: Annotated[str | None, Field(description="Vocalisms only: oohs, hums, chant...")] = None,
    on: Annotated[
        bool | None, Field(description="False turns the layer off in this section.")
    ] = None,
    song: Song = None,
) -> dict[str, Any]:
    """Say what a vocal layer does in a section. Setting words or a cue turns it on there and
    adds the layer to the Brief. No audio is made: use generate_vocals for that. See
    options(vocals) for the ids."""
    saved, note = ops.set_vocal_plan(
        client(), _sid(song), section, layer, lyrics=lyrics, cue=cue, density=density,
        delivery=delivery, kind=kind, on=on,
    )  # fmt: skip
    out = ops.song_summary(saved)
    return {
        "note": note or None,
        "vocal_plan": out.get("vocal_plan", {}),
        "lyrics": ops.lyrics_by_section(saved),
    }


# -- making and changing takes (starts audio) --------------------------------------------------------
@tool("Generate takes", MAKE)
def generate(
    what: Annotated[
        str, Field(description="`song`: the arranged song. `beat`: a 16-bar sketch.")
    ] = "song",
    takes: Annotated[
        int | None, Field(ge=1, le=4, description="How many versions. Default: the Brief's.")
    ] = None,
    song: Song = None,
) -> dict[str, Any]:
    """Start making takes in the background. Returns the new takes at once; they are not ready
    until wait_for_takes says so. Each take uses minutes of the user's GPU."""
    return ops.generate(client(), _sid(song), what, takes)


@tool("Repaint part of a take", MAKE)
def edit_region(
    preset: Annotated[
        str,
        Field(
            description="A Studio preset id: harder_drums, hat_rolls, fill_into_hook, strip_808... See options(edits)."
        ),
    ],
    section: Section = None,
    bars: Bars = None,
    prompt: Annotated[
        str | None, Field(description="What you want, for free_text and some presets.")
    ] = None,
    lanes: Annotated[
        list[str] | None, Field(description="Only these lanes. Default: the preset's.")
    ] = None,
    count: Annotated[int, Field(ge=1, le=4)] = 2,
    take: TakeRef = None,
    song: Song = None,
) -> dict[str, Any]:
    """Make new takes from a finished song take with some bars repainted. The original take is
    unchanged, and the new ones name it as their parent. Give a section or bars, not both."""
    return ops.edit_region(
        client(), _sid(song), take, preset=preset, prompt=prompt or "", section=section,
        bars=bars, lanes=lanes, count=count,
    )  # fmt: skip


@tool("Copy a section's audio", MAKE)
def copy_section(
    source: Annotated[str, Field(description="Section label or bars to copy from.")],
    target: Annotated[str, Field(description="Section label or bar where the copy starts.")],
    lanes: list[str] | None = None,
    take: TakeRef = None,
    song: Song = None,
) -> dict[str, Any]:
    """Copy the audio of one place to another with no AI, so a repeated hook matches exactly.
    Makes a new take."""
    return ops.copy_section(client(), _sid(song), take, source=source, target=target, lanes=lanes)


@tool("Add a beat switch", MAKE)
def beat_switch(
    bar: int,
    subgenre: str | None = None,
    bpm: int | None = None,
    feel: str | None = None,
    key_root: str | None = None,
    key_colour: str | None = None,
    notes: str | None = None,
    count: int | None = None,
    take: TakeRef = None,
    song: Song = None,
) -> dict[str, Any]:
    """Change the beat from a bar on (another subgenre, tempo, feel or key). Makes new takes."""
    return ops.beat_switch(
        client(), _sid(song), take, bar, subgenre=subgenre, bpm=bpm, feel=feel,
        key_root=key_root, key_colour=key_colour, notes=notes, takes=count,
    )  # fmt: skip


@tool("Generate vocals", MAKE)
def generate_vocals(
    layer: Annotated[
        str | None, Field(description="lead, adlibs or vocalisms: make that layer from the plan.")
    ] = None,
    preset: Annotated[
        str | None,
        Field(
            description="Or a Studio vocal preset on a selection (more_adlibs, add_oohs, redo_lead...)."
        ),
    ] = None,
    section: Section = None,
    bars: Bars = None,
    count: Annotated[int, Field(ge=1, le=4)] = 1,
    take: TakeRef = None,
    song: Song = None,
) -> dict[str, Any]:
    """Make vocals over a take from the vocal plan. Needs the vocal model; if it is not ready
    the error says why, and you should tell the user instead of retrying."""
    return ops.make_vocals(
        client(),
        _sid(song),
        take,
        layer=layer,
        preset=preset,
        section=section,
        bars=bars,
        count=count,
    )


@tool("Clear a vocal layer", MAKE)
def clear_vocals(
    layer: str,
    section: Section = None,
    bars: Bars = None,
    take: TakeRef = None,
    song: Song = None,
) -> dict[str, Any]:
    """Remove a vocal layer from some bars. Makes a new take; the old one stays."""
    return ops.clear_vocals(client(), _sid(song), take, layer, section=section, bars=bars)


@tool("Add an instrument", MAKE)
def add_instrument(
    instrument: Annotated[str, Field(description="An instrument id from options(instruments).")],
    section: Section = None,
    bars: Bars = None,
    count: Annotated[int, Field(ge=1, le=4)] = 1,
    take: TakeRef = None,
    song: Song = None,
) -> dict[str, Any]:
    """Add an instrument over some bars of a take. Makes new takes."""
    return ops.add_instrument(
        client(), _sid(song), take, instrument, section=section, bars=bars, count=count
    )


@tool("Sample", MAKE)
def sample(
    action: Annotated[str, Field(description="show, select, config, generate or clear.")],
    file: Annotated[
        str | None, Field(description="select: a file already in the sample library.")
    ] = None,
    config: Annotated[
        dict[str, Any] | None,
        Field(description="config: fields such as loop_bars, time, key, pitch, flip, clean."),
    ] = None,
    description: Annotated[
        str | None, Field(description="generate: what the sample should sound like.")
    ] = None,
    count: int = 1,
    song: Song = None,
) -> dict[str, Any]:
    """The sample the song is built on. Uploading is the user's: the app's Sample screen. Here
    you can show it, pick one from the library, set its loop, tempo and flip, generate one from a
    description, or clear it."""
    c, sid = client(), _sid(song)
    if action == "show":
        return c.sample(sid)
    if action == "select" and file:
        return c.sample_select(sid, file)
    if action == "config" and config:
        return c.sample_config(sid, config)
    if action == "generate" and description:
        return c.sample_generate(sid, description, count)
    if action == "clear":
        return c.sample_clear(sid)
    raise ToolError(
        "Give an action: show, select (with file), config (with config), generate (with description) or clear."
    )


# -- the user's call, and getting files out ----------------------------------------------------------
@tool("Discard or un-discard a take", SAME)
def rate_take(
    take: Annotated[str, Field(description="A take number or id.")],
    rating: Annotated[
        str, Field(description="`discard` to mark it not wanted, `clear` to remove the mark.")
    ],
    song: Song = None,
) -> dict[str, Any]:
    """Mark a take as discarded, or remove the mark. This is only a flag: nothing is deleted.
    Keeping a take is the user's decision and is not available here."""
    if rating not in ("discard", "clear"):
        raise ToolError("rating must be `discard` or `clear`. Keeping a take is up to the user.")
    return ops.rate_take(client(), _sid(song), take, "discard" if rating == "discard" else None)


@tool("Export a take", CHANGE)
def export_take(
    take: TakeRef = None,
    format: Annotated[
        str, Field(description="An export format from options(export), e.g. wav.")
    ] = "wav",  # noqa: A002
    stems: Annotated[bool, Field(description="A zip of the stems instead of the mix.")] = False,
    song: Song = None,
) -> dict[str, Any]:
    """Write the mix (or stems) of a take to the export folder on this computer and return the
    path. Takes made from an uploaded sample are marked practice-only."""
    return ops.export_take(client(), _sid(song), take, format, export_dir(), stems=stems)


# -- resources and prompts --------------------------------------------------------------------------
@server.resource("hhs://songs", mime_type="application/json", name="songs")
def songs_resource() -> str:
    """The list of songs."""
    return json.dumps(client().songs())


@server.resource("hhs://songs/{song_id}", mime_type="application/json", name="song")
def song_resource(song_id: str) -> str:
    """One song with everything: brief, sections, vocal plan, lyrics, all takes."""
    return json.dumps(ops.song_summary(client().song(song_id), ["all"]))


@server.resource("hhs://songs/{song_id}/lyrics", mime_type="text/plain", name="lyrics")
def lyrics_resource(song_id: str) -> str:
    """The lead lyrics of a song, by section."""
    lyrics = ops.lyrics_by_section(client().song(song_id))
    return "\n\n".join(f"[{k}]\n{v}" for k, v in lyrics.items()) or "(no lyrics yet)"


@server.prompt(name="new-song", title="Start a new song")
def new_song_prompt(idea: str) -> str:
    return (
        f"I want to make a song: {idea}\n\n"
        "Use the hhs tools. Start with `options` for the ids you may use, then create the song, set "
        "the Brief and the sections, and tell me the plan before you generate anything. Do not "
        "generate more than two takes until I say so."
    )


@server.prompt(name="write-lyrics", title="Write lyrics for a section")
def write_lyrics_prompt(section: str, theme: str = "") -> str:
    return (
        f"Help me write the lead lyrics for {section}"
        + (f" about: {theme}" if theme else "")
        + ".\n\n"
        "Read the song first (`get_song` with lyrics). Write one line per bar, in my voice and the "
        "song's feel. Run `check_lyrics` with your draft before saving it with `plan_vocals`, and "
        "fix any flagged line. Show me the lines and the counts."
    )


@server.prompt(name="review-take", title="Review a take")
def review_take_prompt(take: str = "") -> str:
    return (
        f"Review take {take or 'the newest finished take'} with `analyze_take` and `render_overview`.\n\n"
        "Tell me what the measurements show (levels, whether each event landed, seams, silence) and "
        "what I should listen for. You cannot hear it, so do not say whether it sounds good. "
        "Suggest at most two edits, and do not start them until I agree."
    )


def main() -> int:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request is just noise
    try:
        server.run("stdio")
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
