"""Write a small finished song with singing in it, for the import smoke script.

    python scripts/ui/make_record.py <out.wav>     (with the app's own Python)

16 bars at 92 BPM, starting 0.4 s before the first downbeat, a voice over bars 5 to 12."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.songs import beat_track, lead_in, voice, wav_bytes

mix = beat_track(92)
bar = 240 / 92
Path(sys.argv[1]).write_bytes(wav_bytes(lead_in(mix + voice(len(mix), 4 * bar, 12 * bar), 0.4)))
