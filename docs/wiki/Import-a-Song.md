# Import a song

Start from a finished track instead of a brief, then rearrange or edit it.

## 1. Choose the file

Press **Import** on the left rail. Pick a WAV, FLAC, MP3, OGG or AIFF of up to 10 minutes and 120 MB. Give it a name and a subgenre. The subgenre only words what the engine is told when it redoes a part later.

![Choosing a file](images/import-pick.png)

## 2. Check the grid

The app reads the tempo, the first downbeat and the key. **Check them before importing**: every later edit cuts on this grid.

![Checking the grid](images/import-grid.png)

Play the preview. A click should sit on every beat, with a higher click on the first beat of each bar.

- Twice too fast or too slow: press **÷2** or **×2**.
- Early or late: move the first bar with **− 1 beat**, **+ 1 beat**, **− 10 ms** or **+ 10 ms**.

The tempo is rounded to a whole BPM, and the audio is stretched only if needed. Anything before the first downbeat keeps a bar of its own.

Press **Import**.

## 3. Edit

The app moves the voice to the **Lead** lane, splits the rest into **Drums + 808** and **Music**, guesses the sections and opens Edit.

![An imported song in Edit](images/import-edit.png)

The section guess is rough. [Fix the lines](Sections-and-Rearranging.md) where they are off.

Splitting the voice needs the [vocal separator](Installation.md#optional-vocal-separator) or the base model. The split of drums and music is approximate: expect some hi-hats in Music.

An imported song has no sketch takes and no Arrange sections to make new songs from.
