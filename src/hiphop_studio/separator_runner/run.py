"""Run one vocal separation with the `audio-separator` package.

This file is run by the separator's own Python (HHS_SEPARATOR_PYTHON), not by the app's: it may
only import the standard library, numpy, soundfile and audio_separator, which that venv has. It
lives in a folder of its own because a script's folder is on its import path, and the app's
`queue.py` would otherwise shadow the standard library's.

    python run.py <input audio> <output folder> <model file name> <model folder>

It leaves `vocals.flac` and `instrumental.flac` in the output folder."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    source, out_dir, model, model_dir = sys.argv[1:5]
    import soundfile as sf
    from audio_separator.separator import Separator

    out = Path(out_dir)
    separator = Separator(output_dir=str(out), output_format="FLAC", model_file_dir=model_dir)
    separator.load_model(model_filename=model)
    made = [p if p.is_absolute() else out / p for p in map(Path, separator.separate(source))]

    vocals = [p for p in made if "(vocals)" in p.name.lower()]
    rest = [p for p in made if p not in vocals]
    if not vocals or not rest:
        print(f"the model {model} gave no vocal stem: {[p.name for p in made]}", file=sys.stderr)
        return 1
    # one other stem (RoFormer) or several (Demucs: drums, bass, other): together they are the rest
    total, rate = None, 0
    for path in rest:
        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        total = data if total is None else total[: len(data)] + data[: len(total)]
    sf.write(str(out / "instrumental.flac"), total.clip(-1.0, 1.0), rate, subtype="PCM_24")
    vocals[0].replace(out / "vocals.flac")
    for path in made:
        path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
