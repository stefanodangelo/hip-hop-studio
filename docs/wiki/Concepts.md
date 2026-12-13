# Concepts

The ideas the rest of the wiki relies on. The [Glossary](Glossary.md) has the short definition of every term.

## Time: beats, bars and sections

Music is counted in **beats**. Four beats make a **bar**. The speed is the **tempo**, given in **BPM** (beats per minute). At 140 BPM one bar lasts about 1.7 seconds.

Bars group into **sections**: **intro**, **verse**, **hook** (the chorus), **bridge** and **outro**. The app numbers bars from 1, and almost everything you do is aimed at bar numbers.

```mermaid
flowchart LR
  I[Intro<br/>4 bars] --> V1[Verse<br/>8 bars] --> H[Hook<br/>8 bars] --> V2[Verse<br/>8 bars] --> O[Outro<br/>4 bars]
```

The **downbeat** is the first beat of a bar. The **bar grid** is the set of all bar lines. The app lines the audio up with this grid (**grid lock**) so that edits can cut exactly on a bar line.

## The sound: drums, 808, key

The **backbeat** is the clap or snare that marks the main hit of a bar. **Hi-hats** are the fast ticking cymbals. The **808** is the deep booming bass, named after a classic drum machine.

The **key** is the root note and mood of the music, such as F minor. **Swing** pushes the off-beats a little late for a looser feel.

## Takes

A **take** is one generated version. There are two kinds:

- **Sketch takes** are 16 bars long. You use them to judge the sound.
- **Song takes** are the whole song, built from your sections.

The **seed** is the number that starts the randomness. The same settings with another seed give another take.

## Lanes and stems

A song take is split into **lanes**, the tracks you see on the timeline:

| Lane | What is on it |
| --- | --- |
| Drums + 808 | Drums and bass |
| Music | Melodies and chords |
| Sample | Your loop, in [sample mode](Samples.md) |
| One per added instrument | For example *Strings section* |
| Lead | The main rapping or singing |
| Ad-libs | Short shouts around the lead |
| Vocalisms | Wordless voice: oohs, hums, chants, chops |

**Stems** are the lanes downloaded as separate audio files, for use in another music program.

## Engines

An **engine** is the AI model that makes the audio.

- **ACE-Step 1.5** runs on your computer. The app can reach it in two ways: through its own API server, or through **ComfyUI**.
- **MiniMax Music 3** is an optional online service that only drafts whole songs.
- A **vocal separator** is an optional tool that pulls the voice out of a finished song.

What works depends on the setup. See [Installation](Installation.md#choose-an-engine).

## Repainting

To **repaint** is to let the engine make some bars again while it listens to one bar on each side. The new audio is joined back on the bar lines. Everything outside the selection stays.

Some actions use no AI at all, such as copying a section, muting the vocals or adding a riser. They are exact and instant.

## Versions and Undo

The app never overwrites audio. Every edit makes a new version from the one before. On screen you only see the newest one, and **Undo** steps back.
