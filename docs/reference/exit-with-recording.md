# Exiting while a voice message is being recorded

`confirm_exit_with_unsent()` (`client/main_window/close_action.py`) is the one
place that asks before an exit the person asked for (the window's close with
"exit", the Exit menu and tray item, closing the current account). It asks, in
this order, only what applies:

1. A voice message is being recorded (active, paused, still opening the
   microphone, or a system-audio recording), in any of the three conversation
   panels or in the Status tab: "Discard and exit" or "Cancel". Cancel is the
   default and Escape. `core/recording_state.py` decides what counts as
   recording; background work that stands down during a recording asks it too.
2. Messages that would be lost: the ones in the send queue, plus the voice
   messages already sent but still being prepared (noise reduction, encoding),
   which reach the queue only afterwards (`voice_dispatcher.pending_count()`).

What is being recorded is looked at again after each question, because a
shortcut can start or end a recording while one is open. A recording nobody was
asked about is asked about; what is discarded is what is recording at the end.
A second request to exit while a question is open (the tray menu) brings that
question to the front, repeats it aloud and changes nothing. Speech alone would not
do: "silence while recording" can mute it.

The recording is discarded only after every question has been answered "exit"
(`discard_recordings()`): if the second dialog is cancelled the recording is
untouched and keeps going. Discarding calls the panel's own
`_cancel_active_recording()` (stops the stream, releases the microphone, removes
the incremental noise-reduction spool), then removes the recorded-audio preview
and its temporary file; each step on each panel is independent. Nothing is ever
sent. There is no unsent "finished" recording state: a recording is either being
made (even paused, with its preview) or it was sent or discarded.

The stream is closed on a background thread, since a driver may block. What to
close is taken on the UI thread first (`_stop_recording_in_background()`), so a
slow close never reaches the stream of a later recording.

A caller with a question of its own asks it first: closing the only account
running asks "closing it quits WinZapp" and then calls this function, whose
answer is final because it discards the recording.

## What is not asked

- A Windows session end (no modal dialog may hold a logoff); the recording is
  lost there, as before.
- Quits WinZapp decides itself.
- The other accounts. Exit closes every account, but each is its own process and
  only the one where Exit was chosen asks: a recording or an unsent message in
  another account is lost without a question.
- A status (voice, photo, video or text) already posted and still uploading.
