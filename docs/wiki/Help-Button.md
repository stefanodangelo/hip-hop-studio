# Help button

Ask the app a question in your own words. It looks the answer up in this wiki and, when the answer is something to do on the screen, shows you how, one step at a time.

## Ask a question

Click **Help** in the top bar, or press `?` when you are not typing in a box. Type what you want, for example *how do I make the beat moodier?*, and press Enter.

It reads the wiki and the screen you are on. Then one of three things happens:

- **A guided tour starts.** The page dims and the first control to use is circled.
- **You get an answer.** If there is nothing to click, the answer appears in the Help panel with the wiki pages it came from.
- **It says the wiki doesn't cover this.** It does not guess.

A small model on your own computer writes the tour, so it can take up to a minute.

## The tour

Each step circles or boxes one control, or points an arrow at it, and a card says what the control does. The progress shows at the bottom of the card.

- To follow a step, use the control yourself. The card turns green and moves on when it sees the new value.
- **Do it for me** sets the value for you. It appears on steps that choose or set a value, and on a step that moves to another screen (**Take me there**).
- **Do it for me** never presses a button that starts work, such as **Make takes**. The tour shows you the button and leaves the press to you.
- **Skip** goes to the next step without setting anything. **Back** returns to the one before.
- If a step is on another screen, the tour takes you there and then continues.
- Press `Esc` or **×** to stop. The Help panel opens again with the answer, and **Replay the tour** starts it again while you are still on the same screen.

> [!NOTE]
> A control that is locked right now, such as Edit before there is a song, is shown but never changed. The card says why it is locked.

## Set it up

Help works best with a small language model on your own computer. Nothing is sent to the internet.

1. Install [Ollama](https://ollama.com).
2. Run `ollama pull qwen3.5:4b`.
3. Run `hhs help status`. It says whether the model answers and how many wiki pages it found.

By default the model runs on the processor, so it leaves the graphics card to the song engine. Another model, another server or the graphics card are set in `.env`; see [Settings and commands](Settings-Reference.md).

Without a model, Help still answers. It shows the passages of the wiki that fit your question, but it cannot make a tour. A banner at the top of the panel says so.

## Good to know

- It answers from the wiki only. If a page is missing or out of date, so is the answer. The pages are read again every time you ask, so a page you edit is picked up without a restart.
- A small model can be wrong. Check the sources listed under the answer.
- Ask one question at a time. If you ask again while it is still working, wait for the first to finish.
- Questions are limited to 500 characters.

## If it does not work

| What you see | What to do |
| --- | --- |
| The banner says the model is not answering | Start Ollama, then run `hhs help status`. |
| The banner says the model is not installed | Run `ollama pull qwen3.5:4b`, or set `HHS_HELP_MODEL` to a model you have. |
| It says the wiki doesn't cover this | Rephrase with the words the app uses, such as *Brief*, *take* or *section*. |
| The Help button is missing | Help is turned off. Remove `HHS_HELP_ENABLED=0` from `.env`. |
| A step says the control is behind another panel | Use the button on the card, or close the panel. |
