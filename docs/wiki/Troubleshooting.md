# Troubleshooting

Start with `uv run hhs doctor`. It reports most setup problems.

## The app

| What you see | What to do |
| --- | --- |
| *Cannot reach the backend* | Start it with `uv run hhs serve` |
| *Web app not built yet* | Run `npm install` and `npm run build` in `web/` |
| Port 8100 is in use | The app is probably running already. Or use `hhs serve --port 8200` |
| *... is not running and HHS_..._ROOT is not set* | Set that folder in `.env`, or start the engine yourself |
| *HipHop Studio is locked* (phone) | Open the link with `?token=` printed on the computer |

## Making audio

| What you see | What to do |
| --- | --- |
| The first take is very slow | The engine is starting. Later ones are faster |
| Vocals are unavailable | Use `HHS_ENGINE=acestep-api` and set `HHS_ACESTEP_BASE_MODEL` |
| Sample mode cannot build | Same as above |
| Take marked **Failed** | Read the message on the card |
| *⚠ Could not lock to the grid* | Make another take. Edits may not cut cleanly on this one |
| *⚠ output clips* | The audio is at full level. Lower a lane level or make another take |
| Key check shows ⚠ | Listen. The check can be wrong on bass-only or sparse audio |
| Lead lane contains the beat | Set `HHS_VOCAL_PATH=extract` and make the vocals again |
| *... takes are already waiting* | At most 8 can queue. Wait for some to finish |
| Out of graphics memory | Close other programs that use the card. Press **Free GPU** and try again |

## Export and import

| What you see | What to do |
| --- | --- |
| MP3 export is refused | Install `ffmpeg` and put it on PATH |
| Imported song drifts off the grid | Check the grid again. A song whose tempo wanders is not corrected |
| Vocals split badly | Install the [vocal separator](Installation.md#optional-vocal-separator) |

## Still stuck?

Open an [issue](https://github.com/stefanodangelo/hip-hop-studio/issues). Include the output of `hhs doctor` and the message on the failed take. Never paste your `.env` file.
