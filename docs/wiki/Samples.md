# Build around a sample

A **sample** here is a short loop of music. In **sample mode** the app builds drums and 808 around it, and the loop decides the tempo and key.

It needs the ACE-Step API with the [base model](Installation.md#choose-an-engine).

Start a new beat, then open **Build around a sample** near the bottom of the brief.

## 1. Load a loop

![Loading a loop](images/sample-load.png)

Choose a file, **Upload** one, or have the AI make one: describe the sound and press **Make samples**. Uploads can be up to 4 minutes long.

## 2. Match it

- **Loop length**: how many bars the loop has in the original: 1, 2, 4 or 8.
- **Starts at**: the second where the loop begins. **Use the suggestion** takes the app's guess.
- **Tempo is really** and **Key is really**: correct the detection. A wrong tempo is often exactly double or half.
- **Time**: *Normal*, *Double* or *Half* the sample's speed. A 70 BPM soul loop under a 140 BPM beat is *Double*.
- **Song tempo**: leave empty to follow the sample. A change **stretches** the loop (changes speed, not pitch). Over 5% you get a warning, over about 12% it is refused.

## 3. Clean and flip

![Matching and flipping](images/sample-flip.png)

- **Clean**: *As recorded*, or *Without drums* to remove the drums already in the loop.
- **Flip**: *Loop as is*, *Chop and re-sequence* (cut into slices and reorder) or *Reverse*.
- **Pitch**: move it up or down in **semitones** (the smallest step on a piano). The song's key moves with it.

Listen to the preview under **Your song**.

## 4. Build

Press **Go to Arrange**, set the sections and press **Make song**. There are no sketch takes in sample mode. The loop gets its own **Sample** lane. Add strings or keys to single sections with **Add an instrument here** in [Edit](Edit.md).

**Stop using this sample** returns to a normal brief.

## Practice or release

An **uploaded** sample is marked *Practice only*. Before you release such a song you need permission from the owners of the recording and of the composition. A loop the AI made is original and is not marked.
