# UI refactor: progressive flow

The app opens on your last song. There are no tabs.

1. **New beat** (sidebar or the empty screen) opens a side pane. Pick a subgenre, then fill in the
   brief. "Build around a sample (optional)" is in the same pane, and a sample locks tempo and key.
   The pane's button makes the takes, or goes to Arrange when a sample is on.
2. **Takes** are on the main page. Keep or discard them. "Edit brief" reopens the pane.
3. **Arrange** is below: sections, events, vocal plan, Make song, song takes with exports.
4. **Edit** is a screen of its own, not part of the page above. It opens once a song take exists,
   from the Edit step in the strip or the "Open the Studio to edit" button under Arrange, and
   "Back to Arrange" returns. It has everything the old Studio tab had, plus **Vocals and
   instrumental**.

The strip at the top (Brief, Takes, Arrange, Edit, Export) shows where the song is. Clicking an open
step scrolls to it, or switches to the Edit screen.

## Edit screen

A player is pinned to the bottom of the window, so the song can be played from anywhere on the
screen without scrolling. It has previous and next section, back and forward one bar, play and
pause, a seek bar, the bar and section under the playhead, and "Loop" for the selected bars. A
press just after a bar or section line goes to the one before. The keyboard does the same when no
text box has focus: Space plays and pauses, the arrow keys move a bar, Shift with an arrow moves a
section. "Play from" above the bar grid starts playback at any bar, and a playhead runs across the
grid and keeps itself in view.

Edits apply in place. Each one makes a single result, and when it finishes the song plays with the
change, from where the player was. Under **Song** is the trail of edits so far and **Undo** for the
last one, which deletes that edit (it cannot be redone). An edit in progress, or one that failed,
shows there too. With more than one song take, a menu picks which one to edit. Arrange lists each
song take once, as it is after its edits.

Underneath nothing is overwritten: every edit is still a take made from the one before, which is
what Undo walks back. That keeps the backend as it was (see R3), at the cost of disk: each step
stores its own lane files and mix until it is undone or the song is deleted.

## Split vocals and mute

`POST /api/projects/{song}/takes/{take}/vocals/split` makes a new version with the vocal lanes
(Lead, Ad-libs, Vocalisms) muted. If the take has no vocal lanes it first asks ACE-Step to extract
singing from the Music and Sample lanes, moves it to Lead and Ad-libs, and mutes those. It refuses
when no clear singing is found.

`POST .../vocals/unmute` makes a version with them playing again.

A take has `muted: [lane names]`. Muted lanes are left out of the play mix, the stems zip and the
exports, and the file name gets `-instrumental`. Later edits of a muted version stay muted.
