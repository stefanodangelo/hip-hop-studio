# UI refactor: progressive flow

The app opens on your last song. There are no tabs.

1. **New beat** (sidebar or the empty screen) opens a side pane. Pick a subgenre, then fill in the
   brief. "Build around a sample (optional)" is in the same pane, and a sample locks tempo and key.
   The pane's button makes the takes, or goes to Arrange when a sample is on.
2. **Takes** are on the main page. Keep or discard them. "Edit brief" reopens the pane.
3. **Arrange** is below: sections, events, vocal plan, Make song, song takes with exports.
4. **Edit** is below that and opens once a song take exists. It has everything the old Studio tab had,
   plus **Vocals and instrumental**.

The strip at the top (Brief, Takes, Arrange, Edit, Export) shows where the song is. Clicking an open
step scrolls to it.

## Split vocals and mute

`POST /api/projects/{song}/takes/{take}/vocals/split` makes a new version with the vocal lanes
(Lead, Ad-libs, Vocalisms) muted. If the take has no vocal lanes it first asks ACE-Step to extract
singing from the Music and Sample lanes, moves it to Lead and Ad-libs, and mutes those. It refuses
when no clear singing is found.

`POST .../vocals/unmute` makes a version with them playing again.

A take has `muted: [lane names]`. Muted lanes are left out of the play mix, the stems zip and the
exports, and the file name gets `-instrumental`. Later edits of a muted version stay muted.
