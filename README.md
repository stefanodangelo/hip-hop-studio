# HipHop Studio

AI-assisted hip-hop beat and song maker: a standalone browser app on top of a headless engine
(ACE-Step 1.5 through ComfyUI and/or ACE-Step's own API server). Runs locally on one GPU
(target: RTX 4070 Ti, 12 GB).

Plan and release order (R0 to R6): see the design doc, summarised in `docs/R0.md`.

## Status

**R0, engine spike.** No UI yet. This release answers: which engine runs which job (generate,
repaint, cover, lego, extract, complete, RoFormer separation), how long it takes, how much VRAM it
uses, and which fallback paths the later releases must take.

## Quick start

```
uv sync            # or: pip install -e ".[dev]"
copy .env.example .env     # then fill in the paths
hhs doctor
hhs spike run --backend both
```

Full runbook: [docs/R0.md](docs/R0.md).

## Layout

- `src/hiphop_studio/engines/`: adapters (ComfyUI client and templates, ACE-Step REST client, process manager)
- `src/hiphop_studio/spike.py`: the R0 spike and its decisions
- `src/hiphop_studio/queue.py`, `api.py`: single-worker job queue and backend API (`hhs serve`)
- `workflows/comfy/`: ComfyUI API-format templates
- `tests/`: run with `pytest` (uses fake engines, no GPU needed)
