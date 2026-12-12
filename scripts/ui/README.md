# Browser smoke scripts

Real Chromium against the app running on fake engines. They check the screens work; they say nothing
about how real ACE-Step output sounds. Not part of `pytest`. They write screenshots to `/tmp`.

```
pip install playwright && playwright install chromium
cd web && npm run build && cd ..
python scripts/ui/run_fake_app.py        # serves http://127.0.0.1:8123, data in /tmp/hhs_ui
python scripts/ui/smoke_arr.py           # Arrangement: events, tag upload, render, stale warning
python scripts/ui/smoke_studio.py        # Studio: repaint, A/B, history, copy, strip to 808
python scripts/ui/smoke_extras.py        # R6: chord lock, MiniMax draft lanes, move vocals, beat switch
python scripts/ui/make_record.py /tmp/record.wav
python scripts/ui/smoke_import.py /tmp/record.wav   # import a song, rearrange it, bring in vocals
```

Clear `/tmp/hhs_ui` between runs and stop the server when done. Each run takes about two minutes.
The R1 smoke (brief and sketch takes) was not kept in sync with the tabs.
