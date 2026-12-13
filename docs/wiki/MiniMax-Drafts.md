# MiniMax drafts

**MiniMax Music 3** is an online service that can draft a whole song. It is optional. Each draft is a **paid request**, and your prompt and lyrics are sent to MiniMax.

## Set it up

Add your key to `.env` and restart the app:

```
HHS_MINIMAX_API_KEY=your-key
```

Keep the key in `.env` only. That file is not committed to git.

## Use it

In the brief, under **Engine**, choose **MiniMax Music 3**, then **Make song** in Arrange.

It makes as many drafts as **Takes per run** says, and each one is paid. Set it to 1 while you try it out.

The draft opens as Drums, Music, Lead and Ad-libs lanes, so you can edit it like any song. All edits run on ACE-Step.

## What to expect

- MiniMax decides the length and tempo. The app stretches or trims the draft to fit your sections and says so on the take.
- A draft with vocals has to be split, which needs the ACE-Step base model. Without it, remove the lead lyrics to get an instrumental.
- **Vocal match** on the take says how well the split worked. A warning means you should listen to the Lead and Music lanes separately.

MiniMax is not available in sample mode.
