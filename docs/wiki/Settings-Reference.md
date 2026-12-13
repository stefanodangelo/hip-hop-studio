# Settings and commands

Settings go in `.env` at the root of the repository. A real environment variable wins over the file. Restart the app after a change. `.env.example` has comments on each one.

## Commands

| Command | What it does |
| --- | --- |
| `hhs serve` | Runs the app on port 8100 (`--port`, `--host`, `--lan`) |
| `hhs doctor` | Checks the setup |
| `hhs help status` | Shows whether the [Help button](Help-Button.md) can reach its model |
| `hhs help ask "question"` | Asks the wiki a question from the terminal |
| `hhs spike run --backend acestep` | Runs each kind of engine job once and writes a report (`comfy`, `both`) |
| `hhs comfy inspect` | Saves the list of ComfyUI's audio nodes |
| `hhs comfy lint` | Checks the ComfyUI templates |
| `hhs sketch bench --subgenre trap` | Makes a batch of takes to compare |

## Settings

| Setting | Meaning | Default |
| --- | --- | --- |
| `HHS_ENGINE` | `acestep-api` or `comfyui` | `acestep-api` |
| `HHS_DATA_DIR` | Where songs are kept | `data` |
| `HHS_HELP_ENABLED` | `0` hides the Help button | `1` |
| `HHS_HELP_PROVIDER` | `ollama`, or `openai` for any OpenAI-compatible server | `ollama` |
| `HHS_HELP_URL` | Where the help model runs | `http://127.0.0.1:11434` |
| `HHS_HELP_MODEL` | The help model | `qwen3.5:4b` |
| `HHS_HELP_DEVICE` | `cpu` or `auto`. CPU keeps the graphics card free for songs | `cpu` |
| `HHS_HELP_WIKI_DIR` | Where the wiki pages are read from | `docs/wiki` |
| `HHS_ACESTEP_ROOT` | ACE-Step folder | none |
| `HHS_ACESTEP_COMMAND` | Command that starts its server | `uv run acestep-api` |
| `HHS_ACESTEP_HOST`, `HHS_ACESTEP_PORT` | Its address | `127.0.0.1`, `8001` |
| `HHS_ACESTEP_API_KEY` | Its key, if it asks for one | none |
| `HHS_ACESTEP_TURBO_MODEL` | Model for everyday jobs | server's choice |
| `HHS_ACESTEP_BASE_MODEL` | Model for vocals, samples, instruments | none |
| `HHS_ACESTEP_THINKING` | `1` uses ACE-Step's planner model (more memory) | `0` |
| `HHS_ACESTEP_TRACK_FIELD`, `HHS_ACESTEP_COMPLETE_FIELD` | Request field names, if your server differs | `track_name`, `complete_track_classes` |
| `HHS_VOCAL_PATH` | `lego` or `extract`: how vocals are made | `lego` |
| `HHS_ACESTEP_LEAD_TRACK`, `HHS_ACESTEP_BACKING_TRACK` | Track names for vocals | `vocals`, `backing_vocals` |
| `HHS_COMFY_ROOT` | ComfyUI folder | none |
| `HHS_COMFY_PYTHON` | ComfyUI's Python | found in its folder |
| `HHS_COMFY_HOST`, `HHS_COMFY_PORT` | Its address | `127.0.0.1`, `8188` |
| `HHS_COMFY_ARGS` | Extra flags, such as `--lowvram` | none |
| `HHS_COMFY_CHECKPOINT` | Model file | `ace_step_1.5_turbo_aio.safetensors` |
| `HHS_COMFY_BASE_CHECKPOINT` | Base model file | none |
| `HHS_SEPARATOR_PYTHON` | Python of the separator environment | none |
| `HHS_SEPARATOR_MODEL`, `HHS_SEPARATOR_MODEL_DIR` | Separator model and folder | a RoFormer model, `data/models` |
| `HHS_SEPARATOR_DEVICE` | `auto` or `cpu` | `auto` |
| `HHS_MINIMAX_API_KEY` | Turns MiniMax on | none |
| `HHS_MINIMAX_URL`, `HHS_MINIMAX_MODEL`, `HHS_MINIMAX_TIMEOUT_S` | MiniMax service | `https://api.minimax.io`, `music-3.0`, `600` |
| `HHS_ACCESS_TOKEN` | Fixed token for phone access | new each start |
| `HHS_JOB_TIMEOUT_S` | Longest one job may take, in seconds | `1200` |
| `HHS_STARTUP_TIMEOUT_S` | Longest wait for an engine to start | `300` |
| `HHS_GPU_INDEX` | Which graphics card | `0` |
