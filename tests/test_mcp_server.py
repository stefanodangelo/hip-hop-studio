"""The MCP server, called the way Claude Code calls it, against the real app on fake engines."""

import json

import pytest

pytest.importorskip("mcp")
pytest.importorskip("PIL")

from fastapi.testclient import TestClient  # noqa: E402
from mcp.client import Client  # noqa: E402

from hiphop_studio import mcp_server, ops  # noqa: E402
from hiphop_studio.api import create_app  # noqa: E402
from hiphop_studio.client import HhsClient  # noqa: E402

from .test_sketch_api import FakeProcess  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


READ_ONLY = {
    "status", "options", "list_songs", "get_song", "analyze_take", "render_overview",
    "check_lyrics", "preview_prompt", "wait_for_takes",
}  # fmt: skip


@pytest.fixture
def api(settings, ace_engine, comfy_engine, tmp_path, monkeypatch):
    monkeypatch.setenv("HHS_HOME", str(tmp_path / "hhs-home"))
    monkeypatch.setenv("HHS_MCP_EXPORT_DIR", str(tmp_path / "exports"))
    app = create_app(
        settings,
        {"acestep-api": ace_engine, "comfyui": comfy_engine},
        processes={"acestep-api": FakeProcess()},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as c:
        monkeypatch.setattr(mcp_server, "_client", HhsClient(http=c))
        yield c


@pytest.fixture
async def mcp(api):
    async with Client(mcp_server.server) as c:
        yield c


async def call(mcp, name, **args):
    result = await mcp.call_tool(name, args)
    return result


def data(result):
    assert not result.is_error, result.content
    return result.structured_content


async def make_song(mcp):
    s = data(await call(mcp, "create_song", title="Night Shift", template="short_32"))
    return s["id"]


async def finish(mcp, **kw):
    out = data(await call(mcp, "wait_for_takes", timeout_s=90, **kw))
    assert out["done"], out
    return out


# -- what Claude sees -----------------------------------------------------------------------------------
async def test_tools_are_described_and_annotated(mcp):
    tools = {t.name: t for t in (await mcp.list_tools()).tools}
    assert len(tools) >= 25
    for name, t in tools.items():
        assert t.description and len(t.description) > 20, name
        assert t.annotations is not None and t.annotations.destructive_hint is False, name
        assert t.annotations.open_world_hint is False, name
        assert bool(t.annotations.read_only_hint) == (name in READ_ONLY), name


async def test_the_users_decisions_have_no_tool(mcp):
    names = {t.name for t in (await mcp.list_tools()).tools}
    assert not {n for n in names if "keep" in n or "delete" in n or "remove_song" in n}
    assert "keep" not in {"discard", "clear"}
    out = await call(mcp, "rate_take", take="1", rating="keep")
    assert out.is_error and "up to the user" in out.content[0].text


async def test_what_claude_reads_up_front_stays_small(mcp):
    assert len(mcp_server.INSTRUCTIONS) < 4096  # Claude Code cuts server instructions at 4096
    tools = (await mcp.list_tools()).tools
    assert sum(len(t.description) for t in tools) < 14000
    assert all(len(t.description) < 1000 for t in tools)


async def test_prompts_and_resources_exist(mcp):
    prompts = {p.name for p in (await mcp.list_prompts()).prompts}
    assert {"new-song", "write-lyrics", "review-take"} <= prompts
    uris = {r.uri for r in (await mcp.list_resources()).resources}
    assert "hhs://songs" in uris


# -- working a song -------------------------------------------------------------------------------------
async def test_a_song_made_and_changed_through_the_tools(mcp, tmp_path):
    sid = await make_song(mcp)
    summary = data(await call(mcp, "get_song"))  # the current song, set by create_song
    assert summary["id"] == sid and [s["label"] for s in summary["sections"]][1] == "verse1"

    brief = data(await call(mcp, "set_brief", changes={"bpm": 138, "instruments": ["piano"]}))
    assert brief["brief"]["bpm"] == 138
    event = data(await call(mcp, "add_event", type="beat_stop", bar=12, length_beats=4))
    assert event["event"]["type"] == "beat_stop"
    plan = data(
        await call(
            mcp,
            "plan_vocals",
            section="verse1",
            layer="lead",
            lyrics="we run the night\nwe own the street",
        )
    )
    assert plan["lyrics"]["verse1"].startswith("we run")
    lyrics = data(await call(mcp, "check_lyrics"))
    assert lyrics["sections"][0]["section"] == "verse1"

    started = data(await call(mcp, "generate", takes=1))
    assert started["new_takes"][0]["status"] in ("queued", "running", "processing")
    done = await finish(mcp)
    assert len(done["ok"]) == 1

    report = data(await call(mcp, "analyze_take"))
    assert report["events"][0]["status"] == "ok" and "bar_db" not in report["levels"]["mix"]

    picture = await call(mcp, "render_overview")
    kinds = [c.type for c in picture.content]
    assert (
        "image" in kinds
        and next(c for c in picture.content if c.type == "image").mime_type == "image/png"
    )

    edit = data(await call(mcp, "edit_region", preset="harder_drums", section="verse1", count=1))
    assert edit["new_takes"][0]["parent"] == done["ok"][0]["id"]
    await finish(mcp)
    data(await call(mcp, "rate_take", take="2", rating="discard"))
    assert data(await call(mcp, "get_song"))["take_counts"] == {"ok": 2}

    exported = data(await call(mcp, "export_take", take="1"))
    assert exported["file"].startswith(str(tmp_path / "exports")) and exported["bytes"] > 1000


async def test_errors_tell_claude_what_to_do_next(mcp):
    out = await call(mcp, "get_song")
    assert (
        out.is_error and "No song chosen" in out.content[0].text and "Next:" in out.content[0].text
    )
    await make_song(mcp)
    out = await call(mcp, "edit_region", preset="harder_drums", section="bridge")
    assert out.is_error and "no finished song take" in out.content[0].text
    out = await call(mcp, "set_brief", changes={"tempo": 90})
    assert out.is_error and "not a Brief field" in out.content[0].text
    out = await call(mcp, "set_brief", changes={"bpm": 999})
    assert out.is_error and "bpm" in out.content[0].text
    out = await call(mcp, "generate", what="album")
    assert out.is_error


async def test_wait_with_nothing_running_returns_at_once(mcp):
    await make_song(mcp)
    out = await finish(mcp)
    assert out == {"song": out["song"], "done": True, "ok": [], "failed": [], "pending": []}


async def test_an_unreachable_app_is_a_clear_message(monkeypatch):
    monkeypatch.setattr(mcp_server, "_client", HhsClient("http://127.0.0.1:9", timeout=1.0))
    async with Client(mcp_server.server) as c:
        out = await c.call_tool("status", {})
    assert (
        out.is_error and "not running" in out.content[0].text and "hhs serve" in out.content[0].text
    )


async def test_results_stay_small_for_a_song_with_many_takes(mcp):
    await make_song(mcp)
    for _ in range(3):
        data(await call(mcp, "generate", takes=1))
        await finish(mcp)
    summary = await call(mcp, "get_song")
    assert len(json.dumps(summary.structured_content)) < 6000
    assert data(await call(mcp, "get_song", include=["takes"]))["takes"][-1]["number"] == 3


async def test_options_and_lists(mcp):
    topics = data(await call(mcp, "options"))["topics"]
    assert "edits" in topics
    presets = data(await call(mcp, "options", topic="edits"))["presets"]
    assert any(p["id"] == "harder_drums" for p in presets)
    assert data(await call(mcp, "list_songs"))["songs"] == []
    assert (await call(mcp, "options", topic="nope")).is_error


# Every route of the app is made reachable for Claude (by a client method, a CLI command and an
# MCP tool) or left out on purpose. A new route fails this test until it is placed in one list.
COVERED = {
    ("GET", "/health"): "status", ("GET", "/engines"): "status",
    ("POST", "/api/engine/start"): "engine start", ("POST", "/api/engine/stop"): "engine stop",
    ("GET", "/api/meta"): "options", ("POST", "/api/preview"): "preview_prompt",
    ("GET", "/api/projects"): "list_songs", ("POST", "/api/projects"): "create_song",
    ("GET", "/api/projects/{song_id}"): "get_song",
    ("PUT", "/api/projects/{song_id}/brief"): "set_brief",
    ("PATCH", "/api/projects/{song_id}"): "rename_song",
    ("POST", "/api/projects/{song_id}/generate"): "generate",
    ("PUT", "/api/projects/{song_id}/arrangement"): "set_sections add_event plan_vocals",
    ("POST", "/api/projects/{song_id}/generate-song"): "generate",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/edit"): "edit_region",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/beat-switch"): "beat_switch",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/copy"): "copy_section",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/vocals"): "generate_vocals",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/vocals/clear"): "clear_vocals",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/instrument"): "add_instrument",
    ("GET", "/api/projects/{song_id}/sample"): "sample",
    ("POST", "/api/projects/{song_id}/sample/select"): "sample",
    ("POST", "/api/projects/{song_id}/sample/config"): "sample",
    ("POST", "/api/projects/{song_id}/sample/generate"): "sample",
    ("POST", "/api/projects/{song_id}/sample/clear"): "sample",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/rating"): "rate_take",
    ("GET", "/api/projects/{song_id}/takes/{take_id}/analysis"): "analyze_take",
    ("GET", "/api/projects/{song_id}/takes/{take_id}/export"): "export_take",
    ("GET", "/api/projects/{song_id}/takes/{take_id}/stems"): "export_take",
}  # fmt: skip
LEFT_TO_THE_USER_OR_THE_PAGE = {
    ("DELETE", "/api/projects/{song_id}"): "deleting a song is the user's",
    ("DELETE", "/api/projects/{song_id}/takes/{take_id}"): "deleting a take is the user's",
    ("GET", "/api/projects/{song_id}/assets"): "uploads are the user's (Import and Assets)",
    ("POST", "/api/projects/{song_id}/assets"): "uploads are the user's",
    ("POST", "/api/imports"): "importing a file is the user's",
    ("GET", "/api/projects/{song_id}/import/analysis"): "import",
    ("GET", "/api/projects/{song_id}/import/preview"): "import",
    ("POST", "/api/projects/{song_id}/import"): "import",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/vocals/import/analyse"): "vocal import",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/vocals/import"): "vocal import",
    ("PUT", "/api/projects/{song_id}/takes/{take_id}/sections"): "Studio hands-on editing",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/rearrange"): "Studio hands-on editing",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/vocals/move"): "Studio hands-on editing",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/vocals/split"): "Studio hands-on editing",
    ("PUT", "/api/projects/{song_id}/takes/{take_id}/vocals/on"): "Studio hands-on editing",
    ("POST", "/api/projects/{song_id}/takes/{take_id}/own-lead"): "Studio hands-on editing",
    ("GET", "/api/projects/{song_id}/takes/{take_id}/peaks"): "for the web player",
    ("GET", "/api/projects/{song_id}/takes/{take_id}/audio"): "for the web player",
    ("GET", "/api/projects/{song_id}/sample/preview"): "for the web player",
    ("POST", "/api/filter-text"): "a web page helper",
    ("GET", "/api/help/status"): "the Help button (`hhs help` is its own command)",
    ("POST", "/api/help/ask"): "the Help button (`hhs help` is its own command)",
    ("POST", "/engines/{name}/start"): "developer: low-level engines",
    ("POST", "/engines/{name}/stop"): "developer: low-level engines",
    ("POST", "/jobs"): "developer: low-level jobs",
    ("GET", "/jobs"): "developer: low-level jobs",
    ("GET", "/jobs/{job_id}"): "developer: low-level jobs",
    ("GET", "/spike/latest"): "developer: the spike report",
}  # fmt: skip


def test_every_route_of_the_app_is_covered_or_left_out_on_purpose(api):
    paths = api.app.openapi()["paths"]  # the stable view: routers are included lazily
    seen = {(m.upper(), path) for path, item in paths.items() for m in item}
    known = set(COVERED) | set(LEFT_TO_THE_USER_OR_THE_PAGE)
    assert not (seen - known), f"new routes with no decision: {sorted(seen - known)}"
    assert not (known - seen), f"listed but not in the app any more: {sorted(known - seen)}"


async def test_every_covered_route_names_a_real_tool_and_command(mcp):
    from hiphop_studio import cli

    tools = {t.name for t in (await mcp.list_tools()).tools}
    commands = {a for a in cli.build_parser()._subparsers._group_actions[0].choices}  # noqa: SLF001
    for route, what in COVERED.items():
        for word in what.split():
            if "_" in word or word in {"status", "options", "generate", "sample"}:
                assert word in tools, (route, word)
    assert {"gen", "edit", "copy", "vocals", "analyze", "export", "engine", "sample"} <= commands


def test_the_ops_and_the_server_share_one_error_type():
    assert ops.HhsError is mcp_server.HhsError


async def test_the_shipped_examples_name_real_tools_and_guard_the_users_calls(mcp):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    tools = {t.name for t in (await mcp.list_tools()).tools}
    rules = json.loads((root / "examples/claude-code/settings.example.json").read_text())[
        "permissions"
    ]
    named = [
        r.removeprefix("mcp__hhs__")
        for k in rules.values()
        for r in k
        if r.startswith("mcp__hhs__")
    ]
    assert named and set(named) <= tools, set(named) - tools
    assert len(named) == len(set(named))  # one decision per tool
    assert not any("(" in r for k in rules.values() for r in k if r.startswith("mcp__"))
    # Everything that spends GPU time asks; the reads never do.
    assert {"generate", "edit_region", "generate_vocals", "add_instrument"} <= set(rules["ask"]) | {
        r.removeprefix("mcp__hhs__") for r in rules["ask"]
    }
    assert not set(READ_ONLY) & {r.removeprefix("mcp__hhs__") for r in rules["ask"]}
    deny = " ".join(rules["deny"])
    for cmd in ("takes keep", "takes delete", "song delete"):
        assert f"hhs {cmd}" in deny and f"uv run hhs {cmd}" in deny

    config = json.loads((root / ".mcp.json").read_text())["mcpServers"]["hhs"]
    assert config["command"] == "uv" and config["args"][-1] == "hhs-mcp"
    assert config["env"]["HHS_URL"] == "http://127.0.0.1:8100"
    assert 'hhs-mcp = "hiphop_studio.mcp_server:main"' in (root / "pyproject.toml").read_text()
