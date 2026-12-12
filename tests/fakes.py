"""In-memory stand-ins for ComfyUI and the ACE-Step API server (no GPU, no models)."""

from __future__ import annotations

import io
import json
import tempfile
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from scipy import signal

from hiphop_studio.engines.base import Engine, EngineError, RunOutput
from hiphop_studio.jobs import JobSpec, JobType

SR = 22050


def tone(seconds: float, freq: float = 220.0, amp: float = 0.3) -> bytes:
    t = np.arange(int(SR * seconds)) / SR
    data = (amp * np.sin(2 * np.pi * freq * t)).astype("float32")
    buf = io.BytesIO()
    sf.write(buf, np.stack([data, data], axis=1), SR, format="FLAC")
    return buf.getvalue()


def beat_audio(seconds: float, bpm: float = 140.0) -> bytes:
    """A small stand-in for a generated beat: kick, hats and a chord, a little off the requested
    tempo and starting slightly late, like real model output."""
    from tests.synth import beat as synth_beat

    real_bpm = bpm * 0.985
    bars = int(seconds * real_bpm / 240) + 2
    data = synth_beat(real_bpm, bars, offset=0.12, sr=SR)
    data = data[: int(seconds * SR)]
    buf = io.BytesIO()
    sf.write(buf, data, SR, format="FLAC")
    return buf.getvalue()


def repaint_audio(raw: bytes, start_s: float, end_s: float, seed: int) -> bytes:
    """What a repaint does to its source: the audio outside the region comes back as it was and
    the region is replaced by something different, a different one for each seed."""
    data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    a = int(start_s * sr)
    b = len(data) if end_s < 0 else min(len(data), int(end_s * sr))
    t = np.arange(b - a) / sr
    freq = 220.0 + 110.0 * (seed % 5)
    data = data.copy()
    data[a:b] = (0.4 * np.sin(2 * np.pi * freq * t))[:, None].astype("float32")
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="FLAC")
    return buf.getvalue()


def vocal_stem(raw: bytes, start_s: float, end_s: float, seed: int) -> bytes:
    """What lego or extract return for a vocal track in these tests: only the new track, silent
    outside the region, a pulsing tone inside it that does not follow the beat."""
    data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    a = int(start_s * sr)
    b = len(data) if end_s < 0 else min(len(data), int(end_s * sr))
    t = np.arange(b - a) / sr
    freq = 300.0 + 40.0 * (seed % 5)
    env = (0.5 * (1 + np.sin(2 * np.pi * 1.37 * t))) ** 2
    out = np.zeros_like(data)
    out[a:b] = (0.25 * env * np.sin(2 * np.pi * freq * t))[:, None]
    buf = io.BytesIO()
    sf.write(buf, out, sr, format="FLAC")
    return buf.getvalue()


def band_stem(raw: bytes, low_hz: float, high_hz: float) -> bytes:
    """What a good vocal extraction returns for a draft whose voices sit in one band: the part of
    the source inside that band. The real model generates its stem; this one is cut out of the
    source, so the split can be checked against known content."""
    data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    sos = signal.butter(4, [low_hz, high_hz], btype="band", fs=sr, output="sos")
    out = signal.sosfiltfilt(sos, data, axis=0).astype("float32")
    buf = io.BytesIO()
    sf.write(buf, out, sr, format="FLAC")
    return buf.getvalue()


LEAD_BAND = (1800.0, 2800.0)  # lead tone at 2.0 kHz, backing tone at 2.6 kHz
BACKING_BAND = (2400.0, 2800.0)


def draft_audio(bars: int, bpm: float, vocals: bool, offset: float = 0.0) -> bytes:
    """A MiniMax-like draft: a beat, plus a lead and a backing voice when `vocals` is set. Slightly
    off the asked tempo, like real output, and written as mp3."""
    seconds = bars * 240 / bpm
    beat = sf.read(io.BytesIO(beat_audio(seconds, bpm)), dtype="float32", always_2d=True)[0]
    t = np.arange(len(beat)) / SR
    if vocals:
        lead = 0.25 * (0.5 * (1 + np.sin(2 * np.pi * 1.37 * t))) ** 2 * np.sin(2 * np.pi * 2000 * t)
        back = 0.2 * (0.5 * (1 + np.sin(2 * np.pi * 0.61 * t))) ** 2 * np.sin(2 * np.pi * 2600 * t)
        beat = beat + (lead + back)[:, None].astype("float32")
    buf = io.BytesIO()
    sf.write(buf, np.clip(0.8 * beat, -1.0, 1.0), SR, format="MP3")
    return buf.getvalue()


def duration_of(raw: bytes) -> float:
    info = sf.info(io.BytesIO(raw))
    return info.duration


# --- ComfyUI -------------------------------------------------------------------------------------
COMFY_OBJECT_INFO: dict[str, Any] = {
    "CheckpointLoaderSimple": {
        "input": {"required": {"ckpt_name": [["ace_step_1.5_turbo_aio.safetensors"]]}},
        "output": ["MODEL", "CLIP", "VAE"],
    },
    "ModelSamplingAuraFlow": {
        "input": {"required": {"model": ["MODEL"], "shift": ["FLOAT", {}]}},
        "output": ["MODEL"],
    },
    "TextEncodeAceStepAudio1.5": {
        "input": {
            "required": {
                "clip": ["CLIP"],
                "tags": ["STRING", {}],
                "lyrics": ["STRING", {}],
                "seed": ["INT", {}],
                "bpm": ["INT", {}],
                "duration": ["FLOAT", {}],
                "timesignature": [["2", "3", "4", "6"]],
                "language": [["en", "ja"]],
                "keyscale": [["E minor", "C major"]],
                "generate_audio_codes": ["BOOLEAN", {}],
                "cfg_scale": ["FLOAT", {}],
                "temperature": ["FLOAT", {}],
                "top_p": ["FLOAT", {}],
                "top_k": ["INT", {}],
                "min_p": ["FLOAT", {}],
            }
        },
        "output": ["CONDITIONING"],
    },
    "ConditioningZeroOut": {
        "input": {"required": {"conditioning": ["CONDITIONING"]}},
        "output": ["CONDITIONING"],
    },
    "EmptyAceStep1.5LatentAudio": {
        "input": {"required": {"seconds": ["FLOAT", {}], "batch_size": ["INT", {}]}},
        "output": ["LATENT"],
    },
    "KSampler": {
        "input": {
            "required": {
                "model": ["MODEL"],
                "seed": ["INT", {}],
                "steps": ["INT", {}],
                "cfg": ["FLOAT", {}],
                "sampler_name": [["euler", "dpmpp_2m"]],
                "scheduler": [["simple", "normal"]],
                "positive": ["CONDITIONING"],
                "negative": ["CONDITIONING"],
                "latent_image": ["LATENT"],
                "denoise": ["FLOAT", {}],
            }
        },
        "output": ["LATENT"],
    },
    "VAEDecodeAudio": {
        "input": {"required": {"samples": ["LATENT"], "vae": ["VAE"]}},
        "output": ["AUDIO"],
    },
    "SaveAudioAdvanced": {
        "input": {
            "required": {
                "audio": ["AUDIO"],
                "filename_prefix": ["STRING", {}],
                "format": [["flac", "mp3"]],
            }
        },
        "output": [],
    },
    "ACEStep15TaskTextEncode": {
        "input": {
            "required": {"clip": ["CLIP"], "text": ["STRING", {}], "task_type": [["repaint"]]},
            "optional": {
                "track_name": [["None"]],
                "lyrics": ["STRING", {}],
                "bpm": ["INT", {}],
                "duration": ["FLOAT", {}],
                "keyscale": [[]],
                "timesignature": [[]],
                "language": [[]],
                "seed": ["INT", {}],
                "cfg_scale": ["FLOAT", {}],
                "temperature": ["FLOAT", {}],
                "top_p": ["FLOAT", {}],
                "top_k": ["INT", {}],
                "min_p": ["FLOAT", {}],
            },
        },
        "output": ["CONDITIONING"],
    },
    "LoadAudio": {"input": {"required": {"audio": [[]]}}, "output": ["AUDIO"]},
    "VAEEncodeAudio": {
        "input": {"required": {"audio": ["AUDIO"], "vae": ["VAE"]}},
        "output": ["LATENT"],
    },
    "ACEStep15NativeEditGuider": {
        "input": {
            "required": {
                "model": ["MODEL"],
                "positive": ["CONDITIONING"],
                "negative": ["CONDITIONING"],
                "source_latents": ["LATENT"],
                "cfg": ["FLOAT", {}],
            },
            "optional": {
                "repaint_start_seconds": ["FLOAT", {}],
                "repaint_end_seconds": ["FLOAT", {}],
            },
        },
        "output": ["GUIDER", "LATENT"],
    },
    "RandomNoise": {"input": {"required": {"noise_seed": ["INT", {}]}}, "output": ["NOISE"]},
    "KSamplerSelect": {"input": {"required": {"sampler_name": [["euler"]]}}, "output": ["SAMPLER"]},
    "BasicScheduler": {
        "input": {
            "required": {
                "model": ["MODEL"],
                "scheduler": [["simple"]],
                "steps": ["INT", {}],
                "denoise": ["FLOAT", {}],
            }
        },
        "output": ["SIGMAS"],
    },
    "SamplerCustomAdvanced": {
        "input": {
            "required": {
                "noise": ["NOISE"],
                "guider": ["GUIDER"],
                "sampler": ["SAMPLER"],
                "sigmas": ["SIGMAS"],
                "latent_image": ["LATENT"],
            }
        },
        "output": ["LATENT", "LATENT"],
    },
}


def make_comfy_app(fail_node: str | None = None) -> FastAPI:
    """Fake ComfyUI. Running a prompt writes a tone as long as the graph's duration, or as long
    as the uploaded source audio when there is a LoadAudio-like input."""
    app = FastAPI()
    state: dict[str, Any] = {"inputs": {}, "history": {}, "files": {}, "prompts": [], "freed": 0}
    app.state.fake = state

    @app.get("/system_stats")
    def stats() -> dict[str, Any]:
        return {
            "system": {"comfyui_version": "0.0-fake", "python_version": "3.12"},
            "devices": [{"name": "fake gpu", "vram_total": 12 * 1024**3}],
        }

    @app.get("/object_info")
    def object_info() -> dict[str, Any]:
        return COMFY_OBJECT_INFO

    @app.post("/upload/image")
    async def upload(request: Request) -> dict[str, str]:
        form = await request.form()
        f = form["image"]
        state["inputs"][f.filename] = await f.read()
        return {"name": f.filename, "subfolder": "", "type": "input"}

    @app.post("/prompt")
    async def prompt(request: Request) -> Response:
        body = await request.json()
        graph = body["prompt"]
        state["prompts"].append(graph)
        errors = {
            nid: {
                "class_type": n["class_type"],
                "errors": [{"message": "Required input is missing", "details": "ckpt_name"}],
            }
            for nid, n in graph.items()
            if n["class_type"] not in COMFY_OBJECT_INFO
        }
        if errors:
            return JSONResponse(
                {
                    "error": {
                        "type": "invalid_prompt",
                        "message": "Prompt outputs failed validation",
                    },
                    "node_errors": errors,
                },
                status_code=400,
            )
        pid = uuid.uuid4().hex
        if fail_node:
            state["history"][pid] = {
                "status": {
                    "status_str": "error",
                    "completed": False,
                    "messages": [
                        [
                            "execution_error",
                            {
                                "node_id": fail_node,
                                "node_type": "KSampler",
                                "exception_message": "CUDA out of memory",
                            },
                        ]
                    ],
                },
                "outputs": {},
            }
            return JSONResponse({"prompt_id": pid})
        seconds = 5.0
        for node in graph.values():
            if "duration" in node["inputs"]:
                seconds = float(node["inputs"]["duration"])
        name = f"{pid[:6]}_00001_.flac"
        state["files"][name] = tone(seconds)
        state["history"][pid] = {
            "status": {"status_str": "success", "completed": True, "messages": []},
            "outputs": {"8": {"audio": [{"filename": name, "subfolder": "hhs", "type": "output"}]}},
        }
        return JSONResponse({"prompt_id": pid})

    @app.get("/history/{pid}")
    def history(pid: str) -> dict[str, Any]:
        return {pid: state["history"][pid]} if pid in state["history"] else {}

    @app.get("/view")
    def view(filename: str, subfolder: str = "", type: str = "output") -> Response:
        return Response(state["files"][filename], media_type="audio/flac")

    @app.post("/free")
    def free() -> dict[str, bool]:
        state["freed"] += 1
        return {"ok": True}

    @app.post("/interrupt")
    def interrupt() -> dict[str, bool]:
        return {"ok": True}

    return app


# --- ACE-Step API --------------------------------------------------------------------------------
def make_acestep_app(fail_labels: tuple[str, ...] = (), band_stems: bool = False) -> FastAPI:
    app = FastAPI()
    state: dict[str, Any] = {"tasks": {}, "files": {}, "submitted": []}
    app.state.fake = state

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"data": {"status": "ok"}, "code": 200}

    @app.get("/v1/models")
    def models() -> dict[str, Any]:
        return {"data": {"models": [{"name": "acestep-v15-turbo"}, {"name": "acestep-v15-base"}]}}

    @app.post("/release_task")
    async def release(request: Request) -> dict[str, Any]:
        form = await request.form()
        fields = {k: v for k, v in form.items() if isinstance(v, str)}
        src = form.get("src_audio")
        src_bytes = await src.read() if src is not None else None
        state["submitted"].append(fields)
        task_id = uuid.uuid4().hex
        task = fields.get("task_type", "text2music")
        track = fields.get("track_name", "")
        if f"{task}/{track}" in fail_labels or task in fail_labels:
            state["tasks"][task_id] = {"status": 2, "result": "task not supported for this model"}
        else:
            seconds = (
                duration_of(src_bytes) if src_bytes else float(fields.get("audio_duration", 10))
            )
            name = f"{task_id}.flac"
            if task == "repaint" and src_bytes:
                state["files"][name] = repaint_audio(
                    src_bytes,
                    float(fields.get("repainting_start", 0)),
                    float(fields.get("repainting_end", -1)),
                    int(fields.get("seed", 0)),
                )
            elif task == "extract" and src_bytes and band_stems:
                state["files"][name] = band_stem(
                    src_bytes, *(BACKING_BAND if track == "backing_vocals" else LEAD_BAND)
                )
            elif task in ("lego", "extract") and src_bytes:
                state["files"][name] = vocal_stem(
                    src_bytes,
                    float(fields.get("repainting_start", 0)),
                    float(fields.get("repainting_end", -1)),
                    int(fields.get("seed", 0)),
                )
            else:
                state["files"][name] = beat_audio(seconds, float(fields.get("bpm", 140)))
            state["tasks"][task_id] = {
                "status": 1,
                "result": json.dumps([{"file": f"/v1/audio?path={name}", "status": 1}]),
            }
        return {"data": {"task_id": task_id, "status": "queued"}, "code": 200}

    @app.post("/query_result")
    async def query(request: Request) -> dict[str, Any]:
        body = await request.json()
        out = []
        for tid in body["task_id_list"]:
            t = state["tasks"].get(tid)
            if t:
                out.append({"task_id": tid, **t})
        return {"data": out, "code": 200}

    @app.get("/v1/audio")
    def audio(path: str) -> Response:
        return Response(state["files"][path], media_type="audio/flac")

    return app


# --- MiniMax --------------------------------------------------------------------------------------
def make_minimax_app(
    api_key: str = "test-key", bars: int = 32, vocals: bool = False, error_code: int = 0
) -> FastAPI:
    """POST /v1/music_generation as MiniMax documents it: Bearer key, JSON body, hex audio in
    data.audio and base_resp.status_code 0 on success. `bars` is how long the draft comes out."""
    import re

    app = FastAPI()
    state: dict[str, Any] = {"bodies": [], "auth": [], "bars": bars, "vocals": vocals}
    app.state.fake = state

    @app.post("/v1/music_generation")
    async def music(request: Request) -> dict[str, Any]:
        body = await request.json()
        state["bodies"].append(body)
        state["auth"].append(request.headers.get("authorization"))
        if request.headers.get("authorization") != f"Bearer {api_key}":
            return {"base_resp": {"status_code": 1004, "status_msg": "login fail"}}
        if error_code:
            return {"base_resp": {"status_code": error_code, "status_msg": "nope"}}
        m = re.search(r"(\d+) BPM", body.get("prompt", ""))
        bpm = float(m.group(1)) if m else 120.0
        audio = draft_audio(state["bars"], bpm, state["vocals"] and not body.get("is_instrumental"))
        return {
            "data": {"audio": audio.hex(), "status": 2},
            "extra_info": {"music_duration": 1},
            "base_resp": {"status_code": 0, "status_msg": "success"},
        }

    return app


# --- the vocal separator ----------------------------------------------------------------------------
class FakeSeparator(Engine):
    """Stands in for the separation model: the "voice" in these tests is whatever sounds between
    1.8 and 2.8 kHz, so what it returns can be checked against what went in."""

    name = "separator"

    def __init__(self, fail: str = "") -> None:
        self.calls = 0
        self.fail = fail

    def supports(self, job_type: JobType) -> tuple[bool, str]:
        return job_type is JobType.SEPARATE, "only separates"

    def run(self, spec: JobSpec, out_dir: Path) -> RunOutput:
        self.calls += 1
        if self.fail:
            raise EngineError(self.fail)
        out_dir.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=out_dir))
        data, sr = sf.read(str(spec.source_audio), dtype="float32", always_2d=True)
        sos = signal.butter(6, LEAD_BAND, btype="band", fs=sr, output="sos")
        vocals = signal.sosfiltfilt(sos, data, axis=0).astype("float32")
        outputs = [folder / "vocals.flac", folder / "instrumental.flac"]
        sf.write(str(outputs[0]), vocals, sr)
        sf.write(str(outputs[1]), np.clip(data - vocals, -1.0, 1.0), sr)
        return RunOutput(outputs)
