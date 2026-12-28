# The status bar and NVDA+End

`main_window/status_bar.py` owns a plain `wx.StatusBar`, one field per item
(the items and their texts: `core/status_bar.py`). It exists from the moment
the main window is built, before any sync or API answer, and its text comes
from the catalog (every locale), so it is there on first start, after an
update and when the window starts hidden in the tray.

## How NVDA finds it

`api.getStatusBar()` in NVDA does not look for a window class. It asks Windows
for the object under the foreground window's bottom-left corner and walks up
the parents until one has the status bar role; `NVDA+End` then joins the names
of that object's children. Whatever is under that corner is what gets read: a
bar that is not along the bottom edge reads as a list row or a button.

## What goes wrong

wxWidgets lays the bar out only while the frame is on screen. WinZapp restores
the window from the tray with `ShowWindow(SW_SHOWMAXIMIZED)` and starts it
maximized, and a frame resized that way, or while hidden or minimized, keeps
the bar's old rectangle while the panels around it are laid out for the new
size. The tray-restore path is inferred from the code;
a never shown `wx.Frame` reproduces the same symptom in both wxPython 4.2.4 and 4.4.0:
after `SetSize`, the panel follows and the bar stays where it was.

## What the code does

`StatusBarMixin.keep_status_bar_at_bottom()` compares the bar's rectangle with
`core.status_bar.bar_rect_at_bottom()` (full width, bottom edge of the native
client area) and moves it only when they differ. It is queued once per burst
from size, show, maximize and activate events and from `restore_window()`, and
runs through `wx.CallAfter`, never inside the event, so it adds no timer and moves the bar
only when its rectangle differs. It does not touch focus or speech.

## Not covered

Measured only on a hidden frame and by source reading; NVDA itself, dark
theme with font scale, DPI 100 to 250 and RTL were not tried on a visible
window (rule 1 of CLAUDE.md). `tests/test_status_bar_placement.py` holds the
geometry and the real-frame case.

## Rules for anything shown in the status bar

Every temporary status has a defined end: say what ends it (completion,
cancel, failure, a timeout or the owner closing) and wire that event to the
status, not to a later repaint.

Completion, cancel and failure each update the status they belong to. A
status never claims a state that stopped being true (playing after the end,
a download at 100 percent long after it finished, a search after it closed).

The status reflects the owner's real current state, read from the owner
(the BASS channel state, the transfer tracker), never from the text already
on screen.

A late callback of an older operation must not change the state of a newer
one: compare the operation's identity (message id, transfer id, ticket)
before touching shared state.

Ending a playback frees its resources, and the visual and the accessible text
come from the same values so NVDA+End and the screen agree. Pausing is its
own state ("Paused"), not "Playing".

## What BASS reports (measured on the no-sound device)

BASS_ChannelIsActive returns 1 while playing, 3 when paused, and 0 (stopped)
for a natural end, a manual channel stop, a stop of the device (BASS_Stop) and
a freed handle (where position and length also raise). The
state alone therefore does not tell the end from a cut-off, and neither does
the position: all three app speeds end within 5 percent of the length (1.5x
stops 214 bytes short of 8820 for a 0.2 s clip, 16 bytes of 88200 for 2 s), but
a stop from outside in the last 10 to 200 ms leaves the channel just as close.
Only `BASS_SYNC_END` separates them: measured with real BASS at tempo 0, 50 and
100 (the app's 1.0x, 1.5x and 2.0x), it fires once at a natural end and never at
a device stop or a channel stop.

So `core/end_signal.EndSignal` puts that sync on every channel the panel plays,
and `core/playback_state.finish_verdict()` decides:

- the signal came: the message ended. It counts as played and the next one follows;
- no signal, stopped near the end: wait up to 0.3 s for it (it is raised on
  BASS's own thread), then it is a cut-off;
- no signal, stopped earlier: a cut-off at once. The message is unloaded, not
  marked as played and not followed by the next one, and Enter plays it again
  from where it stopped;
- a channel on which BASS refused the sync falls back to the position: within
  5 percent of the length (at least 65536 bytes) it ended.

A stalled channel (state 2) cannot occur with local files.

## How the text is put together

`compose_fields()` in `core/status_bar.py` is the one place where the bar's
texts are made. Each item is one native field (NVDA+End joins the fields with
a space), and each field is closed with `core/sentence_end.close_sentence()`,
the rule the message rows use too (`ui/conversation_panel/row_punctuation.py`
imports it): a full stop is added unless the text already ends in a pause, so
"Connected" becomes "Connected." and "Syncing..." stays. Two facts in one
field (unread messages and chats, uploads and downloads) are two sentences in
the translation itself, never split by code. Values such as 14:08, 01:23 / 03:45,
45% or a file name end in a letter, digit or sign that is not a pause, so they
are closed like any word and are never rewritten inside.

The selected-messages item shows nothing for no selection, "One message
selected." for one and "Selected messages: N." from two. N is the explicit
selection (`ConversationsPanel.selected_messages`, the set the group actions
use), counted over the messages still in the list. The native
`GetSelectedItemCount()` is 1 for any focused row, so it is never read.

## A video without a picture

When ffmpeg is missing or cannot start, the player has no frame pipe and no
frame timer to notice the end: `VideoPlayer._without_picture()` then marks the
picture as finished and starts the timer, so the playback ends with its sound (a
video with no sound ends at once, with its temporary copy removed and the status
bar repainted). An ffmpeg that exits or fails on the file ends its pipe the same
way. An ffmpeg that stays alive and silent is ended too: with a sound, 2 s after the sound has fully ended (a pause, a slow decode and buffering are left alone while the sound is playing or paused); without a sound, after 20 s with no frame at all (ffmpeg decodes faster than real time, a seek starts a new count, and the person can stop the playback at any moment).

## Held seek key and the end-of-playback callback

- A held seek key makes a request every ~30 ms. Measured with the real ffmpeg on
  a 20 s synthetic 640x360 clip over a 4 s hold: before, 20 ffmpeg starts and
  2.1 s of CPU (about a third of one core); now 7 starts and 0.7 s. The first
  request of a burst starts at once, so a single press is not delayed; a request
  within 150 ms of the previous one waits for 120 ms of quiet, at most 0.5 s, so
  the picture still follows a long hold, and the final position is exact. The sound
  and the spoken position never wait. The measurement used the same ffmpeg command
  line in a script, not the running player.
- The end-of-playback sync is removed before the stream is stopped or dropped
  (`_stop_audio`), and `channels_freed()` runs before `BASS_Free`, after which no
  sync of a freed channel is ever removed (BASS frees syncs with their channel).
