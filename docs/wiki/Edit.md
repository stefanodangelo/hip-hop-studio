# Edit

**Edit** changes parts of a finished song without redoing the rest. It opens once you have a song take.

![The Edit screen](images/edit.png)

## Around the screen

- **Transport** (top): previous and next section, back and forward one bar, play, loop, and a display with bar, time, tempo, key and section.
- **Timeline**: bar numbers, the sections, the events from Arrange, then one track per [lane](Concepts.md#lanes-and-stems). A **clip** is one block of audio on a track.
- **Inspector** (right): the tabs **Selection**, **Vocals** and **Song**.
- **Describe it** (bottom): change the selection in your own words.

With more than one song take, pick which one to edit under **Song**.

## Select bars

Drag across the tracks. **Snap** decides what a drag picks: whole **Sections** or single **Bars**. Shift+click stretches the selection. The **From bar** and **To bar** boxes set it exactly.

![Bars 13 to 20 selected](images/edit-selection.png)

## Pick a change and apply it

Choose a **preset** in the Selection tab, or right-click the selection. Then press **Apply**.

![The right-click menu](images/edit-menu.png)

| Preset | What it does | Uses AI |
| --- | --- | --- |
| Harder drums | Repaints drums and 808 | Yes |
| Add hi-hat rolls | Adds a roll in the last bar of the selection | Yes |
| Fill into the next section | Puts a drum fill in the bar *before* the selection | Yes |
| Switch up the beat here | New drums and music to the end of the section, same tempo and key | Yes |
| Copy from another section | Pastes the audio of other bars here | No |
| Strip to 808 | Adds an *808 only* event | No |
| Add an instrument here | One new instrument, on its own track | Yes |
| Redo the lead | Sings the lead again from the lyrics | Yes |
| More ad-libs, Fewer ad-libs, Echo the last words | New ad-libs | Yes |
| Add oohs, Add hums, Add a chant | New vocalisms | Yes |
| Clear a vocal layer here | Silences one voice layer | No |

*New melody, same chords* is greyed out: it is not built yet.

For repaint presets, the **target** button on a track header chooses whether that track may change.

One edit covers at most 16 bars.

![An added strings track in the hook](images/edit-instrument.png)

## Describe it

Type a request such as *darker 808, more space in the drums* in the bar at the bottom and press **Repaint**.

## Undo and History

Edits apply **in place**: when one finishes, the song plays with the change. **Undo** removes the last edit and cannot be redone. **History** lists every step.

![History](images/edit-history.png)

## Move a vocal to another track

Drag a selected vocal clip up or down onto another vocal track. The app asks before it moves it. The **Song** tab has the same action. No AI is involved.

![The Song tab](images/edit-song.png)

## Keys

| Key | Action |
| --- | --- |
| Space | Play or pause |
| ← → | Back or forward one bar |
| Shift + ← → | Previous or next section |

Clicking a bar number plays from there.

More: [Sections and rearranging](Sections-and-Rearranging.md), [Beat switch](Beat-Switch.md). When you are happy, go to [Export](Export.md).
