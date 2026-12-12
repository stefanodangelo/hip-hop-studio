"""Isolate the vocals of a piece of audio.

Two ways, and both go through the job queue so they never overlap a generation:

  roformer  a dedicated separation model in a venv of its own (HHS_SEPARATOR_PYTHON). It cuts the
            performance out of the mix, so this is the one to use for a real vocal take.
  extract   ACE-Step's extract task, the fallback. It is a generative model, so the stem has to be
            lined up with the mix again and can be a different performance (docs/NOT_COVERED.md).

Results are cached next to the project's assets, so placing the same file twice, or at another bar,
does not separate it again."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import uuid
from dataclasses import dataclass
from math import gcd
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from .config import Settings
from .jobs import JobResult, JobSpec, JobType
from .render import write_flac

SEPARATOR = "separator"  # the backend name of the dedicated model in the job queue
SINGING_DB = -28.0  # a vocal stem this far below the mix is leftover, not singing


@dataclass
class Stems:
    vocals: np.ndarray
    instrumental: np.ndarray  # the source without the vocals, so the two add back to it
    backing: np.ndarray | None  # extract only: the backing vocals, which are part of `vocals`
    method: str  # "roformer" or "extract"
    singing: bool  # False: no clear voice was found
    fit_pct: float | None = None  # extract only: how well the stem matches the mix


def to_stereo(data: np.ndarray, sr: int, target: int) -> np.ndarray:
    x = np.repeat(data, 2, axis=1) if data.shape[1] == 1 else data[:, :2]
    if sr != target:
        g = gcd(sr, target)
        x = signal.resample_poly(x, target // g, sr // g, axis=0).astype("float32")
    return x.astype("float32")


def fit_length(x: np.ndarray, n: int) -> np.ndarray:
    if len(x) >= n:
        return x[:n]
    return np.pad(x, ((0, n - len(x)), (0, 0)))


def run_queued(
    base: Any, backend: str, song_id: str, spec: JobSpec, timeout_s: float, before: Any
) -> list[str]:
    """Submit one job and wait for it. Must not be called from the queue's own thread."""
    done = threading.Event()
    box: dict[str, JobResult | None] = {"result": None}

    def finished(record: Any) -> None:
        box["result"] = record.result
        done.set()

    base.jobs.submit(
        backend,
        spec,
        out_dir=base.store.audio_dir(song_id) / "_tmp",
        before=before,
        on_done=finished,
    )
    if not done.wait(timeout=timeout_s):
        raise TimeoutError("the engine did not answer in time")
    result = box["result"]
    if result is None or result.status != "ok" or not result.outputs:
        raise RuntimeError(
            result.error if result and result.error else "the engine returned no audio"
        )
    return result.outputs


def _write_source(base: Any, song_id: str, audio: np.ndarray, sr: int) -> Path:
    folder = base.store.audio_dir(song_id) / "_tmp"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"separate-src-{uuid.uuid4().hex[:10]}.wav"
    sf.write(str(path), np.clip(audio, -1.0, 1.0), sr, subtype="PCM_24")
    return path


def _read_stem(path: Path, sr: int, n: int) -> np.ndarray:
    data, asr = sf.read(str(path), dtype="float32", always_2d=True)
    return fit_length(to_stereo(data, asr, sr), n)


def extract_stems(
    base: Any, settings: Settings, song_id: str, audio: np.ndarray, sr: int, seed: int
) -> dict[str, np.ndarray]:
    """The "vocal" and "backing" stems ACE-Step extracts from `audio`, at its rate and length."""
    src = _write_source(base, song_id, audio, sr)
    stems: dict[str, np.ndarray] = {}
    try:
        for name, track in (
            ("vocal", settings.acestep_lead_track),
            ("backing", settings.acestep_backing_track),
        ):
            spec = JobSpec(
                JobType.EXTRACT, track=track, model="base", source_audio=src,
                duration_s=max(10.0, len(audio) / sr), seed=seed, label=f"extract/{track}",
            )  # fmt: skip
            spec.validate()
            out = Path(
                run_queued(
                    base, base.backend, song_id, spec, settings.job_timeout_s * 2 + 60,
                    lambda: base.manager.ensure(base.backend),
                )[0]
            )  # fmt: skip
            try:
                stems[name] = _read_stem(out, sr, len(audio))
            finally:
                out.unlink(missing_ok=True)
    finally:
        src.unlink(missing_ok=True)
    return stems


def file_hash(path: Path) -> str:
    h = hashlib.sha1()  # noqa: S324 - a cache key, not security
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


class Separation:
    def __init__(self, base: Any, settings: Settings) -> None:
        self.base = base
        self.settings = settings

    def status(self) -> dict[str, Any]:
        """Which method a separation would use now, and why."""
        engine = self.base.jobs.engine(SEPARATOR)
        ok, why = engine.supports(JobType.SEPARATE) if engine else (False, "no separator engine")
        if ok:
            model = self.settings.separator_model
            return {"ready": True, "method": "roformer", "model": model, "why": ""}
        if self.base.backend == "acestep-api" and self.settings.acestep_base_model:
            return {
                "ready": True, "method": "extract", "model": self.settings.acestep_base_model,
                "why": f"using ACE-Step extract, which can change the performance: {why}",
            }  # fmt: skip
        return {
            "ready": False, "method": "none", "model": "",
            "why": f"{why}, or HHS_ACESTEP_BASE_MODEL for the ACE-Step fallback",
        }  # fmt: skip

    def separate(self, song_id: str, source: Path, audio: np.ndarray, sr: int, seed: int) -> Stems:
        """Stems of `audio`, which is the decoded `source` file (the cache is keyed by it)."""
        status = self.status()
        if not status["ready"]:
            raise RuntimeError(status["why"])
        method = status["method"]
        cache = self.base.store.assets_dir(song_id) / ".stems"
        slug = re.sub(r"[^A-Za-z0-9]+", "-", status["model"])[:40]
        key = f"{file_hash(source)}-{method}-{slug}"
        meta_path = cache / f"{key}.json"
        vocals_path, backing_path = cache / f"{key}-vocals.flac", cache / f"{key}-backing.flac"
        if meta_path.is_file() and vocals_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            vocals = _read_stem(vocals_path, sr, len(audio))
            backing = _read_stem(backing_path, sr, len(audio)) if backing_path.is_file() else None
        else:
            if method == "roformer":
                vocals, backing, meta = self._roformer(song_id, audio, sr), None, {}
            else:
                vocals, backing, meta = self._extract(song_id, audio, sr, seed)
            write_flac(vocals_path, np.clip(vocals, -1.0, 1.0), sr)
            if backing is not None:
                write_flac(backing_path, np.clip(backing, -1.0, 1.0), sr)
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
        fit = meta.get("fit_pct")
        if fit is None:
            level = float(np.sqrt(np.mean(vocals**2)))
            whole = float(np.sqrt(np.mean(audio**2)))
            singing = level > max(1e-3, whole * 10 ** (SINGING_DB / 20))
        else:
            from .draft import FIT_WARN_PCT  # noqa: PLC0415 - draft imports this module

            singing = fit >= FIT_WARN_PCT
        return Stems(vocals, (audio - vocals).astype("float32"), backing, method, singing, fit)

    def _roformer(self, song_id: str, audio: np.ndarray, sr: int) -> np.ndarray:
        def free_gpu() -> None:
            if self.settings.separator_device != "cpu":
                self.base.manager.stop()  # 12 GB may not hold an engine and the separator

        src = _write_source(self.base, song_id, audio, sr)
        spec = JobSpec(
            JobType.SEPARATE, source_audio=src, duration_s=len(audio) / sr, label="separate"
        )
        try:
            outputs = run_queued(
                self.base, SEPARATOR, song_id, spec, self.settings.job_timeout_s * 2 + 60, free_gpu
            )
        finally:
            src.unlink(missing_ok=True)
        try:
            return _read_stem(Path(outputs[0]), sr, len(audio))
        finally:
            for path in outputs:
                Path(path).unlink(missing_ok=True)
            shutil.rmtree(Path(outputs[0]).parent, ignore_errors=True)

    def _extract(
        self, song_id: str, audio: np.ndarray, sr: int, seed: int
    ) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
        from .draft import fit_vocal  # noqa: PLC0415 - draft imports this module
        from .regions import shift_audio  # noqa: PLC0415

        stems = extract_stems(self.base, self.settings, song_id, audio, sr, seed)
        fit = fit_vocal(audio, stems["vocal"], sr)
        lag, gain = int(round(fit["lag"])), fit["gain"]
        vocals = (shift_audio(stems["vocal"], lag) * gain).astype("float32")
        backing = (shift_audio(stems["backing"], lag) * gain).astype("float32")
        return vocals, backing, {"fit_pct": fit["fit_pct"]}
