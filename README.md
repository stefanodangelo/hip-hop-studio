# HipHop Studio

AI-assisted hip-hop beat and song maker: a standalone browser app on top of a headless engine
(ACE-Step 1.5 through ComfyUI and/or ACE-Step's own API server). Runs locally on one GPU
(target: RTX 4070 Ti, 12 GB).

**How to use it:** see the [wiki](https://github.com/stefanodangelo/hip-hop-studio/wiki).

## Status

- **R0, engine spike** (done in code, run it on your GPU): which engine runs which job, how long,
  how much VRAM.
- **R1, beat sketchpad**: Brief screen, phrase tables and banned-word filter, takes,
  player, export.
- **R2, arranged beat**: sections, bar events (stops, drop-out, filter, riser, tag),
  grid lock, Drums + 808 / Music lanes, stems export.
- **R3, Studio**: select bars and lanes, repaint presets, copy a section, A/B versions,
  history and undo.
- **R4, vocals**: lead, ad-libs and vocalisms per section in one voice, redo any of
  them in the Studio, your own recording, 5-stem export.
- **R5, samples and instruments**: build a beat around a loop (upload or AI-made), match
  its tempo and key, flip it, add an instrument on one section.
- **R6, drafts, beat switch, phone**: whole-song MiniMax drafts that open as editable
  lanes, a beat switch across tempo or key joined on the bar line, an optional chord lock with a
  Harmony Check on the Music lane, and phone access over Wi-Fi (`hhs serve --lan`).
- **Import and bring in vocals**: start from a finished song and rearrange it, or put the voice
  from another file (your rapper's take) on your beat.
- **DAW-style UI**: one window with a step switcher, a song rail, timelines with waveforms and an
  inspector. In Edit you drag across bars, then pick a preset, right-click, or describe the change.

## Quick start

```
uv sync            # or: pip install -e ".[dev]"
copy .env.example .env     # then fill in the paths
hhs doctor
hhs spike run --backend both          # R0
cd web && npm install && npm run build && cd ..
hhs serve                             # open http://localhost:8100
hhs serve --lan                       # also listen on your Wi-Fi: prints a link for the phone
```

## Claude Code: the CLI and the MCP

Claude Code can work on your songs through the running app, the same way the web page does.
Nothing here touches a song folder or an engine: the app stays the only writer, so what Claude
does shows up in your browser, and what you do in the browser is what Claude sees next.

```
uv sync --extra mcp          # the MCP SDK and Pillow (already in the dev extra)
hhs serve                    # the app must be running
```

**The MCP server.** The repo's `.mcp.json` registers it as `hhs`. Open the repo in VS Code with
Claude Code and approve the server once when it asks; `/mcp` then lists it. To use it from another
folder, run `claude mcp add --scope user hhs -- uv run --project <this repo> --extra mcp hhs-mcp`.
It has about 30 tools: read the song, change the Brief, sections, events and vocal plan, make
takes, edit bars, copy a section, add vocals or an instrument, then measure the result
(`analyze_take`, `render_overview`) and `wait_for_takes`. It also offers three prompts
(`/mcp__hhs__new-song`, `write-lyrics`, `review-take`) and the song as a resource.

**The `hhs` commands.** The same operations from a terminal, which is what Claude uses when you
ask it to run commands, and what you use to check its work. Every command takes `--json`.

```
hhs song new "Night Shift" --subgenre trap --template short_32
hhs brief set bpm=140 instruments=piano,cello
hhs vocals plan verse1 lead --lyrics @verse1.txt
hhs lyrics check                       # syllables per bar against the tempo
hhs gen song --takes 2 --wait
hhs analyze                            # levels by bar and lane, did each event land
hhs overview --out take.png            # the take as a picture
hhs edit harder_drums --section verse1 --wait
hhs takes keep 3                       # yours: Claude has no tool for it
```

Exit codes: 0 done, 1 the app failed, 2 bad request (nothing changed), 3 app not reachable,
4 a take failed, 5 refused (a busy take, a limit), 6 still running after `--timeout`.

**What Claude cannot do, on purpose.** Keep a take, delete a take or a song, or bring in files
from outside (uploads, imports, vocal import): those are yours, in the app. It can mark a take
as discarded, which only sets a flag. Claude also cannot hear: `analyze_take` is a measurement
(levels, whether events landed, seams, silence), and says so.

**Permissions.** `examples/claude-code/settings.example.json` is a starting point for
`.claude/settings.json`: read-only and no-audio tools are allowed, anything that spends GPU time
asks, and `hhs takes keep` and the delete commands are denied. A Claude Code deny rule on a Bash
command stops the form Claude usually writes, not every way to run it, so treat it as a guard
rail rather than a lock. `examples/claude-code/CLAUDE.md.example` is a working agreement you can
copy next to it.

| Variable | Used for |
| --- | --- |
| `HHS_URL` | where the app is (default `http://127.0.0.1:8100`) |
| `HHS_ACCESS_TOKEN` | the token, if the app runs with `--lan` on another machine |
| `HHS_HOME` | where the current song is remembered (default `~/.hhs`) |
| `HHS_MCP_EXPORT_DIR` | where the MCP's `export_take` writes (default `<data dir>/exports`) |

## Vocal separator (optional)

Isolating a voice from a full song works best with a separation model. It runs from a Python
environment of its own, so its PyTorch does not touch the app's. These steps have not been tried on
this project yet.

```
uv venv data/separator-venv
uv pip install --python data/separator-venv torch --index-url https://download.pytorch.org/whl/cu124
uv pip install --python data/separator-venv "audio-separator[gpu]"
```

Then put the full path of `data/separator-venv/Scripts/python.exe` in `.env` as
`HHS_SEPARATOR_PYTHON` and run `hhs doctor`. The model is downloaded on first use, and `ffmpeg`
must be on PATH. Without the separator the app falls back to ACE-Step `extract`, which needs
`HHS_ACESTEP_BASE_MODEL`.

## Help button (optional)

The **Help** button in the app answers questions from the wiki and, when the answer is something
to do on screen, plays a guided tour: the page dims, the control to use is circled, and each step
says what it does. Install [Ollama](https://ollama.com), run `ollama pull qwen3.5:4b`, and ask.
It works for any wiki and any screen: the controls are read from the page, and the wiki is read
from `docs/wiki`, so a new page or control needs no change here. Without a model, Help falls back
to the wiki's own text. `hhs help status` checks it, `hhs help ask "..."` asks from the terminal,
and the `HHS_HELP_*` settings are in `.env.example`.

## Layout

- `src/hiphop_studio/engines/`: adapters (ComfyUI client and templates, ACE-Step REST client, process manager)
- `src/hiphop_studio/spike.py`: the R0 spike and its decisions
- `src/hiphop_studio/queue.py`, `api.py`, `routes.py`: single-worker job queue and the backend API (`hhs serve`)
- `src/hiphop_studio/brief.py`, `phrases.py`, `banned.py`, `prompt.py`: the Brief and how it becomes a prompt
- `src/hiphop_studio/draft.py`, `engines/minimax_engine.py`, `beat_switch.py`, `tempomap.py`, `harmony.py`, `access.py`: R6
- `src/hiphop_studio/importer.py`, `sectionguess.py`, `vocal_import.py`, `align.py`, `separate.py`: importing songs and vocals
- `src/hiphop_studio/projects.py`, `sketch.py`, `export.py`, `keycheck.py`: songs, takes, export, key check
- `src/hiphop_studio/guide/`: the Help button's backend (wiki search, model client, tour checking)
- `src/hiphop_studio/client.py`, `ops.py`, `cli_remote.py`, `mcp_server.py`, `analysis.py`, `lyrics_check.py`, `overview.py`: the CLI and MCP for Claude Code
- `web/`: the browser app (React, Vite, TypeScript); `web/src/guide/` is the Help button and its tour
- `workflows/comfy/`: ComfyUI API-format templates
- `tests/`: run with `pytest` (uses fake engines, no GPU needed)

## Wiki

The wiki pages live in `docs/wiki/`. A push to `main` that changes them publishes them to the
[GitHub wiki](https://github.com/stefanodangelo/hip-hop-studio/wiki), so edit them here, not there.
`_Sidebar.md` sets the page order, which also drives the Previous and Next buttons.

Preview them locally with MkDocs, then open http://127.0.0.1:8000/Home/:

```
scripts\preview_wiki.ps1      # Windows
scripts/preview_wiki.sh       # Linux, macOS, Git Bash
```
