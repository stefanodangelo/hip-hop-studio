# Arrange

**Arrange** is where you plan the whole song on a timeline: which sections, how long, what happens in them.

![Arrange with a 32-bar layout](images/arrange.png)

## Sections

**Start from a layout** fills in a ready-made order:

| Layout | Sections (bars) |
| --- | --- |
| Standard, 64 bars | intro 4, hook 8, verse 16, hook 8, verse 16, hook 8, outro 4 |
| Short, 32 bars | intro 4, verse 8, hook 8, verse 8, outro 4 |
| One loop, 16 bars | verse 16 |

Click a section to change its **Kind** and **Bars** in the inspector, or move it with **← Earlier** and **Later →**. Press **+** between two sections to add one. A section is 1 to 64 bars long. The song is 4 to 256 bars.

The AI is told where each section starts, but it can land a few beats off.

## Events

An **event** is an exact change that the app applies itself, without AI. It happens on the bar you pick.

Click a bar in the **Drums + 808** or **Music** row, then choose an event.

![Adding an event](images/arrange-add-event.png)

| Event | What it does |
| --- | --- |
| Beat stop | Silences the beat for 2, 4 or 8 beats |
| Drop-out | Removes the drums for one bar, often just before a new section |
| 808 only | Keeps kick and 808, mutes the rest |
| Filter | Makes the music gradually clearer (*opens*) or more muffled (*closes*) |
| Riser | A rising sweep or reverse cymbal that ends exactly on the bar |
| Producer tag | Plays a short audio file of yours, usually a producer's name |

Click an event to change or delete it.

![Events on the timeline, with a filter selected](images/arrange-events.png)

*Hat roll* and *Beat switch* are greyed out here because they need the AI. Find them in [Edit](Edit.md) and [Beat switch](Beat-Switch.md).

## Make the song

Press **Make song**. It makes as many **song takes** as the brief's *Takes per run* says. They appear under the timeline.

![Song takes](images/arrange-song-takes.png)

Each card says how the take was lined up with the bar grid:

- **Tempo 137.9 → 140 BPM** means the audio was stretched to the tempo you asked for.
- **Drift** is how far the beat still wanders from the grid.
- **⚠ Could not lock to the grid** means no clear beat was found.

Events are heard when you play or export. If you change the sections after making a take, its card warns you that the music still follows the old layout.

## Levels

The **Levels & vocals** tab has one slider per lane, from −24 to +12 dB. **dB** (decibel) is the unit of loudness, and 0 leaves the lane as made.

![Levels and vocals](images/arrange-levels-vocals.png)

Next: add [Vocals](Vocals.md), or press **Next: Edit**.
