# Installation

The app has two parts: a Python backend and a web page. Both run on your computer. The AI engine is installed separately.

## What you need

- An NVIDIA graphics card. The app is built for an RTX 4070 Ti with 12 GB.
- Python 3.10 or newer, and [uv](https://docs.astral.sh/uv/) or pip.
- Node.js 18 or newer, to build the web page.
- `ffmpeg` on your PATH, for MP3 export and for changing tempo without changing pitch.
- At least one engine: [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5) or ComfyUI with the ACE-Step 1.5 checkpoint.

## Install

```
git clone https://github.com/stefanodangelo/hip-hop-studio
cd hip-hop-studio
uv sync
copy .env.example .env
cd web
npm install
npm run build
cd ..
```

On Linux or macOS use `cp` instead of `copy`. Without uv, run `pip install -e ".[dev]"`, and leave out `uv run` in the commands below.

## Choose an engine

Open `.env` in a text editor. It holds your settings.

| You want | ACE-Step API | ComfyUI |
| --- | --- | --- |
| Takes and songs | Yes | Yes |
| Repainting in Edit | Yes | Yes, with an extra node pack |
| Vocals | Yes, with the base model | No |
| Build around a sample | Yes, with the base model | No |
| Add an instrument | Yes, with the base model | No |

**ACE-Step API (recommended, does everything).** Set:

```
HHS_ENGINE=acestep-api
HHS_ACESTEP_ROOT=C:/path/to/ACE-Step-1.5
HHS_ACESTEP_BASE_MODEL=<base model name>
```

The **base model** is a second ACE-Step model that vocals, samples and added instruments need. The everyday **turbo** model cannot do them. Download it first; its name is listed by the API server at `GET /v1/models`.

**ComfyUI.** Set:

```
HHS_ENGINE=comfyui
HHS_COMFY_ROOT=C:/path/to/ComfyUI
```

Put `ace_step_1.5_turbo_aio.safetensors` in ComfyUI's `models/checkpoints`. Repainting also needs the [ComfyUI_RyanOnTheInside](https://github.com/ryanontheinside/ComfyUI_RyanOnTheInside) node pack.

Every setting is listed in [Settings and commands](Settings-Reference.md).

## Check the setup

```
uv run hhs doctor
```

`doctor` lists the graphics card, the folders, what is running and what is missing. A line starting with `FAIL` needs attention. You can ignore it for an engine you don't use.

## Start the app

```
uv run hhs serve
```

Open `http://localhost:8100`. On Windows you can run `scripts\startup\launch_api.ps1` instead. It builds the web page if needed, creates `.env` if it is missing and starts the app. It picks ComfyUI when `.env` names no engine.

`scripts\startup\launch_comfy_ui.ps1` starts ComfyUI on its own, for when you want it to stay running after the app stops.

## Optional: vocal separator

A separator gives cleaner results when you [import a song](Import-a-Song.md) or [bring in vocals](Bring-in-Vocals.md). It has its own Python environment, so it doesn't disturb the app.

```
uv venv data/separator-venv
uv pip install --python data/separator-venv torch --index-url https://download.pytorch.org/whl/cu124
uv pip install --python data/separator-venv "audio-separator[gpu]"
```

Then set `HHS_SEPARATOR_PYTHON` to the full path of `data/separator-venv/Scripts/python.exe`. The model downloads on first use. Without a separator the app uses ACE-Step, which needs the base model.

## Where your songs are kept

Songs are saved in the `data/projects` folder of the repository. A deleted song moves to `data/trash`. To keep them somewhere else, set `HHS_DATA_DIR`.
