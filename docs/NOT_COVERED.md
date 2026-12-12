# What is not covered yet

Everything R0 to R6 does that was not proven on real hardware, was approximated, or was left out
on purpose. Read this before trusting a result. Last updated after R6.

## A. Never run on the real thing

All engine tests use fakes (a fake ACE-Step API and a fake ComfyUI). No job has ever run on the
4070 Ti. These are the open questions, most important first.

| # | Open question | Why it matters | How to close it |
| --- | --- | --- | --- |
| A1 | The R0 spike has not run: no timings, no VRAM numbers, engine choice (ACE-Step API or ComfyUI) not made | Every later release assumes ACE-Step's API | `hhs doctor`, then `hhs spike run --backend acestep`; send `data/spike/<time>/report.md` |
| A2 | ACE-Step field names for lego and extract (`HHS_ACESTEP_TRACK_FIELD`), complete (`HHS_ACESTEP_COMPLETE_FIELD`) and repaint (`repainting_start`, `repainting_end`) are inferred, not read from its docs | Vocals (R4), samples (R5) and Studio edits fail or do nothing if wrong | The spike report lists the fields it sent and the error if one failed |
| A3 | ComfyUI: only `generate.json` ships and its input names are inferred from the official template | ComfyUI cannot do repaint, lego, extract, complete or separation until templates exist | `hhs comfy inspect`, send `data/comfy_nodes.json`, or export your workflow in API format |
| A4 | Whether ACE-Step follows BPM, key and section tags well enough | Section boundaries and the "Mario" or music-box drift were designed around guesses | Make 10 trap takes and listen; the key check flags drift |
| A5 | Grid lock on real output: how far real tempo wanders inside a take | Lock fixes a steady offset or tempo error, not a wandering tempo. It reports drift and warns | Make a song take and read "drift" on the take; over about 30 ms it warns |
| A6 | Repaint on real audio: does it leave the context bars alone, and does a lane edit pull in other instruments? | The splice assumes the context bars come back unchanged. It checks and corrects timing and level, not content | Run `hhs spike run --only repaint` and listen to a Studio edit with A/B |
| A7 | Speed on real songs: the lane split took about 8 s per minute of audio on the build machine's CPU; render and splice times on a 3-minute song are unmeasured | Long songs may feel slow after each take | Time one 64-bar take |
| A9 | Vocals (R4) through lego: whether ACE-Step's `lego` task with track `vocals` or `backing_vocals` returns only the new vocal stem, whether it follows the lyrics and the bar region, and whether `HHS_ACESTEP_LEAD_TRACK` and `HHS_ACESTEP_BACKING_TRACK` are the right names | If lego returns the whole mix, the vocal lanes contain the beat again and the mix doubles it. The app warns when a stem follows the beat's rhythm closely | Make vocals for one hook, solo the Lead lane (Studio grid or stems export) and listen. If it has the beat in it, set `HHS_VOCAL_PATH=extract` and try again |
| A10 | Vocal quality: whether one voice holds across sections and jobs, whether ad-libs land in gaps, whether the voice presets sound like their names, whether lyrics are sung in time | The same seed and voice words are sent every time, which is a request, not a guarantee | Make a 3-section vocal take and listen for voice changes between sections |
| A11 | Sample mode through `complete`: whether ACE-Step's complete task keeps the sample, follows its tempo and key, and adds only drums and bass when asked for `drums` and `bass` (the class names are guesses, `HHS_ACESTEP_COMPLETE_FIELD` too) | The Drums + 808 lane is the percussive and low-end part of the completed song. If the sample has its own bass or hits, they land there as well as in the Sample lane | Build one song from a soul loop, solo the Drums + 808 lane (stems export) and listen for the sample leaking in |
| A12 | Tempo and key detection on real records: tuned for loops with a clear pulse | Swung, live-drummer or dense samples may be read at half or double speed, or in the relative key. The screen shows the confidence and lets you correct both | Try three of your own samples. Note any where it was wrong |
| A13 | Stretch and pitch quality: a phase vocoder written for this app, not a studio warper | Within 5% is fine on tonal loops. Beyond that, or on drum-heavy loops, hits smear. Pitch shifts of more than 4 semitones sound processed | Listen to the preview at +3 and at 98 BPM against a 90 BPM loop |
| A14 | MiniMax API: the request and response were written from MiniMax's published reference (`POST /v1/music_generation`, model `music-3.0`, Bearer key, hex audio in `data.audio`, error codes in `base_resp`), and tested against a fake server only. Whether your key, region and account reach `api.minimax.io`, whether `is_instrumental` and the `[Inst]` tag behave, and the exact audio format returned are unconfirmed | No draft can be made if one of these differs. The app reports MiniMax's own error text on the take | Set `HHS_MINIMAX_API_KEY`, make one instrumental draft of the short layout, read the error on the take if it fails. Do not paste the key anywhere but `.env` |
| A15 | Draft length and tempo: MiniMax sizes the song itself and has no tempo or duration field. The BPM and key go into the prompt as words. How close drafts come to your arrangement is unknown | A draft at 118 BPM is stretched 19% to 140, which smears drums; a draft of 48 bars against 32 is trimmed. The take card says both | Make three drafts and read the notes on the cards |
| A16 | Splitting vocals out of a draft by ACE-Step `extract` on the whole song: whether the base model takes a 2 to 4 minute file, fits 12 GB, returns a stem that is part of the mix (not a regeneration), and uses the track names `vocals` and `backing_vocals` (`HHS_ACESTEP_LEAD_TRACK`, `HHS_ACESTEP_BACKING_TRACK`) | If the stem is regenerated, subtracting it leaves ghost vocals in Music and the Lead lane is wrong. The vocal match percentage is meant to show this | Make a sung draft, solo Lead, Ad-libs and Music in the stems export and listen. Send me the vocal match number with what you heard |
| A17 | The vocal match threshold (3%) and the measure itself were set on synthetic audio. Real vocals under real beats may score very differently | A good split could be flagged, or a bad one pass | After A16, tell me the number for a split you judge good and one you judge bad |
| A18 | Beat switch on real audio: the second generation's downbeat is placed by grid lock, which finds a steady offset. If the model's first bar starts late or with a pickup, the new beat starts slightly off the bar line, and the cut can clip a reverb tail of the old beat | The join is exact on the bar line; what sits on either side of it is the model's | Make a switch at a section start and listen across the line with A/B |
| A19 | LAN access on Windows and on a phone: firewall prompt, the phone browser's cookie handling, audio playback over http, and whether your router isolates Wi-Fi clients | Nothing in the phone path was run on a phone | `hhs serve --lan`, open the second link on the phone, play a take |
| A8 | Windows specifics: starting and stopping ComfyUI and ACE-Step, paths with spaces, and whether `ffmpeg` is on PATH | Without ffmpeg grid lock changes tempo by resampling, which moves pitch slightly, and MP3 export is refused | `hhs doctor` should show ffmpeg; install it if not |

## B. Approximations in what exists

- **Lane split is DSP, not a trained model.** Drums + 808 and Music come from harmonic/percussive
  separation plus a low-end split (R2). Expect hats in Music and bass harmonics in either. The
  RoFormer route through ComfyUI (`separate.json`) is not shipped.
- **Section boundaries are approximate.** The AI is given section tags and can land a few beats off.
  Events and edits use the bar grid, so they are exact.
- **One lane is changed by repainting the whole mix** and keeping one lane of the result (R3), so a
  lane edit costs the same as a full edit and inherits the cruder lane split.
- **Studio context is 1 bar each side** (the plan's number). More may keep the key steadier; it is
  one constant (`CONTEXT_BARS`) to try.
- **Timing and level checks are heuristics.** Up to 50 ms of timing error and about 6 dB of level
  are corrected. Beyond that the splice is used as is and the take shows what it measured.
- **Loudness normalisation is gain only** (-14 LUFS, -1 dB peak ceiling). A very peaky song stays
  quieter than -14 because there is no limiter.
- **Sketch takes (R1) are always 16 bars.** The loop length reaches the model only as words.
- **The key check is advisory** and can be wrong on sparse or bass-only audio.
- **The A/B player uses two audio elements.** Switching keeps the position, but sync is only as
  tight as the browser allows. There is no waveform.
- **Edit takes keep their own lane files, mix and render.** Many versions use disk. Deleting a take
  moves its children up to its parent.
- **No redo.** Undo is picking the parent; every version stays, so nothing is lost.

- **Vocal jobs run one section at a time over a mix.** Each job hears the beat (and the earlier
  layers) for its section plus one bar each side. Long sections over 32 bars are refused: split them.
- **A failed vocal step is skipped, not retried.** The take is kept if at least one step worked and
  lists the parts that failed. Redo them from the Studio.
- **Levels are loudness-matched, not mixed.** Each vocal piece is matched to a fixed level (lead
  -20, ad-libs -24, vocalisms -26 dBFS RMS) before the Arrangement level sliders apply.

- **A draft's lanes are a model split plus DSP** (R6): the vocals are an extracted stem taken out of
  the draft, Drums + 808 and Music a harmonic/percussive split of the rest. Ad-libs holds *all*
  the backing the model finds; it only becomes Vocalisms where you move it.
- **Chord lock is a text request.** ACE-Step and MiniMax follow chord names loosely. The Harmony
  Check, not the lock, tells you what you got. Nothing checks that the chords played are the ones
  named.
- **Harmony Check scores a relative pair, not every key.** It can say "leans to the relative major"
  but a song in a different key altogether is only caught by the general key estimate shown with it.
- **A beat switch has two beats and one set of sections.** Vocal plans, the sample and added
  instruments are not carried across it. A second switch replaces everything after its bar.
- **Every MiniMax draft is a paid request**, and a draft with a bad split cannot be retried
  without paying again, so check the vocal match before making more.
- **Sample mode keeps Music empty.** The sample and the instruments you add have their own lanes, and
  the Drums + 808 lane is a DSP split of the completed song, so it can carry some of the sample.
- **Instruments have no lane level slider until a take has them**, and an added instrument is matched
  to a fixed level (-22 dBFS RMS) before your sliders apply.

## C. Left out on purpose, with the release that adds it

| Item | Where it goes |
| --- | --- |
| "New melody, same chords" (lego) in the Studio | Still off. The base model is now used for vocals, but this preset was not built in R4 |
| Karaoke-model fallback (generate full vocals, then split lead from backing) | Not built. R4 has the `extract` fallback instead (`HHS_VOCAL_PATH=extract`) |
| Reuse one generated hook for the next hook across different lengths | R4 copies only between sections of equal bars (`same as`) |
| Vocal lane events (a stop that mutes the vocal, a vocal filter) | Events change Drums + 808 and Music only. Vocals follow levels, not events |
| Pitch or timing correction of vocals, vocal effects (reverb, delay, auto-tune) | Not scheduled |
| Waveform view with draggable loop points, warp markers for loops with a drifting tempo | Not scheduled. Loop points are typed or suggested; drift is not corrected |
| Clean: remove the sample's vocals, or keep one vocal phrase for chops | Not built. Only "without drums" (a filter) exists. Vocal removal needs a separation model |
| Extra instruments built together with the sample (the Brief's 0 to 2 extras) | Not built. Sample mode clears the Brief instruments; add them per section with "Add an instrument here" |
| Per-section flips (reverse only in the bridge, say) | Not built. One flip for the whole song; chop varies by section |
| Beat switch as a drawable Arrangement event | Not scheduled. It is a Studio action because it is a new generation; the event type points there |
| More than one switch kept as separate beats, vocals carried across a switch | Not scheduled. A switch replaces everything after its bar |
| A trained karaoke or vocal-separation model for drafts | Not built. Drafts use ACE-Step `extract`; the command-line separators (Demucs and others) are not wired in |
| MiniMax cover and lyrics-writing endpoints | Not built. Only whole-song drafts |
| Streaming or a progress bar for a draft | Not built. The take shows "Making it" until MiniMax answers |
| A password login for phone access | Not built. A token in the link and a cookie |
| Cover (same notes, new sound) in the Studio | Not scheduled. "Describe it" repaints only |

## UI refactor (branch refactor/ui-progressive-flow)

- **U1.** Split vocals on a take whose singing is inside the Music or Sample lane uses ACE-Step
  `extract` on the whole song and subtracts the result. It was only run against synthetic tones.
  Listen to the Lead lane before trusting it. If the engine finds nothing clear it refuses and says so.
- **U2.** A muted version stays muted through later edits. Unmute makes a new version. There is no
  per-bar mute.
- **U3.** The mockup's single timeline with lanes, sections and a side inspector was not built.
  Arrange and Edit are one page with the existing panels in order. The Brief form is long in the pane.
- **U4.** The progress strip unlocks Edit and Export once a song take exists. Arrange is always open,
  because a song can be made without short takes first.
- **U5.** Not tried on a real phone.

## D. Testing gaps

- No test has touched a GPU, a real model or the real MiniMax API. The automated tests use fakes and
  synthetic audio.
- The browser smoke runs (real Chromium against the fake engines) were run by hand. They are now kept
  in `scripts/ui/` and are not part of `pytest`. The R1 smoke script was not kept in sync with the
  UI refactor (there are no tabs now).
- Nothing was tested on Windows or on a phone. The layout was checked in a narrow desktop window.
- Audio quality was never judged by ear. Tests check that audio is where it should be, not that it
  sounds good.

## E. What to do first

1. A1 and A2: run the spike and send `report.md`. Everything else depends on it.
2. A4 to A6: make one song take, edit eight bars, and tell me what you hear.
3. A8: confirm `ffmpeg` is on PATH.
4. R6: A14 (one instrumental MiniMax draft), then A16 and A17 (one sung draft, listen to the lanes), then
   A18 (one beat switch at a section start) and A19 (the phone link).
