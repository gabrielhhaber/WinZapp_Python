# Exiting while a voice message is being recorded

`confirm_exit_with_unsent()` (`client/main_window/close_action.py`) is the one
place that asks before an exit the person asked for (the window's close with
"exit", the Exit menu and tray item, closing the current account). It asks, in
this order, only what applies:

1. A voice message is being recorded (active, paused, still opening the
   microphone, or a system-audio recording), in any of the three conversation
   panels: "Discard and exit" or "Cancel". Cancel is the default and Escape.
2. Messages waiting in the send queue (unchanged).

The recording is discarded only after every question has been answered "exit"
(`discard_recordings()`): if the second dialog is cancelled the recording is
untouched and keeps going. Discarding calls the panel's own
`_cancel_active_recording()` (stops the stream, releases the microphone, removes
the incremental noise-reduction spool), then removes the recorded-audio preview
and its temporary file; each step on each panel is independent. Nothing is ever
sent. A message that was already sent is in the send queue, which is the second
question. There is no unsent "finished" recording state: a recording is either
being made (even paused, with its preview) or it was sent or discarded.

A Windows session end never asks (no modal dialog may hold a logoff); the
recording is lost there, as before. Quits WinZapp decides itself do not ask.

`close_current_account` asks once more when no other account runs ("closing
the only account quits WinZapp"), so it calls `confirm_exit_with_unsent(window,
discard=False)` and discards the recordings itself only after that box.
