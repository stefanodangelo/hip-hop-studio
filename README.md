# HipHop Studio

AI-assisted hip-hop beat and song maker: a standalone browser app on top of a headless engine
(ACE-Step 1.5 through ComfyUI and/or ACE-Step's own API server). Runs locally on one GPU
(target: RTX 4070 Ti, 12 GB).

Plan and release order (R0 to R6): see the design doc, summarised in `docs/R0.md`.

## Status

- **R0, engine spike** (done in code, run it on your GPU): which engine runs which job, how long,
  how much VRAM. [docs/R0.md](docs/R0.md)
- **R1, beat sketchpad**: Brief screen, phrase tables and banned-word filter, takes,
  player, export. [docs/R1.md](docs/R1.md)
- **R2, arranged beat**: sections, bar events (stops, drop-out, filter, riser, tag),
  grid lock, Drums + 808 / Music lanes, stems export. [docs/R2.md](docs/R2.md)
- **R3, Studio**: select bars and lanes, repaint presets, copy a section, A/B versions,
  history and undo. [docs/R3.md](docs/R3.md)
- **R4, vocals**: lead, ad-libs and vocalisms per section in one voice, redo any of
  them in the Studio, your own recording, 5-stem export. [docs/R4.md](docs/R4.md)
- **R5, samples and instruments**: build a beat around a loop (upload or AI-made), match
  its tempo and key, flip it, add an instrument on one section. [docs/R5.md](docs/R5.md)
- **R6, drafts, beat switch, phone**: whole-song MiniMax drafts that open as editable
  lanes, a beat switch across tempo or key joined on the bar line, an optional chord lock with a
  Harmony Check on the Music lane, and phone access over Wi-Fi (`hhs serve --lan`).
  [docs/R6.md](docs/R6.md)
- **Import and bring in vocals**: start from a finished song and rearrange it, or put the voice
  from another file (your rapper's take) on your beat. [docs/UI.md](docs/UI.md)
- **UI refactor, progressive flow** (this branch): the app opens on your song, "New beat" opens a
  side pane with the brief and an optional sample, and arranging and editing are one workspace.
  Edit has a "Split vocals and mute" button, so a version can export as the instrumental.
  [docs/UI.md](docs/UI.md)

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

## Layout

- `src/hiphop_studio/engines/`: adapters (ComfyUI client and templates, ACE-Step REST client, process manager)
- `src/hiphop_studio/spike.py`: the R0 spike and its decisions
- `src/hiphop_studio/queue.py`, `api.py`, `routes.py`: single-worker job queue and the backend API (`hhs serve`)
- `src/hiphop_studio/brief.py`, `phrases.py`, `banned.py`, `prompt.py`: the Brief and how it becomes a prompt
- `src/hiphop_studio/draft.py`, `engines/minimax_engine.py`, `beat_switch.py`, `tempomap.py`, `harmony.py`, `access.py`: R6
- `src/hiphop_studio/importer.py`, `sectionguess.py`, `vocal_import.py`, `align.py`, `separate.py`: importing songs and vocals
- `src/hiphop_studio/projects.py`, `sketch.py`, `export.py`, `keycheck.py`: songs, takes, export, key check
- `web/`: the browser app (React, Vite, TypeScript)
- `workflows/comfy/`: ComfyUI API-format templates
- `tests/`: run with `pytest` (uses fake engines, no GPU needed)
