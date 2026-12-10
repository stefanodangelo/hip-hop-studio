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
  them in the Studio, your own lead, 5-stem export. [docs/R4.md](docs/R4.md)
- **R5, samples and instruments** (this branch): build a beat around a loop (upload or AI-made), match
  its tempo and key, flip it, add an instrument on one section. [docs/R5.md](docs/R5.md)

## Quick start

```
uv sync            # or: pip install -e ".[dev]"
copy .env.example .env     # then fill in the paths
hhs doctor
hhs spike run --backend both          # R0
cd web && npm install && npm run build && cd ..
hhs serve                             # R5: open http://localhost:8100
```

## Layout

- `src/hiphop_studio/engines/`: adapters (ComfyUI client and templates, ACE-Step REST client, process manager)
- `src/hiphop_studio/spike.py`: the R0 spike and its decisions
- `src/hiphop_studio/queue.py`, `api.py`, `routes.py`: single-worker job queue and the backend API (`hhs serve`)
- `src/hiphop_studio/brief.py`, `phrases.py`, `banned.py`, `prompt.py`: the Brief and how it becomes a prompt
- `src/hiphop_studio/projects.py`, `sketch.py`, `export.py`, `keycheck.py`: songs, takes, export, key check
- `web/`: the browser app (React, Vite, TypeScript)
- `workflows/comfy/`: ComfyUI API-format templates
- `tests/`: run with `pytest` (uses fake engines, no GPU needed)
