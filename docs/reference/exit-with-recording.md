# Exiting while a voice message is being recorded

`confirm_exit_with_unsent()` (`client/main_window/close_action.py`) is the one
place that asks before an exit the person asked for (the window's close with
"exit", the Exit menu and tray item, closing the current account). It asks, in
this order, only what applies:

0. Exit only (menu, tray): another account is recording a voice message; see
   "The other accounts" below.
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

The questions about a recording carry a "Don't show again" box, which counts only
together with "Discard and exit" and turns off `confirm_exit_recording` (this
account) or `confirm_exit_other_recording` (the others). Both belong to the
account where Exit is chosen, like the other confirmations, are on by default
and are rows of Settings > Interface > Confirmations, the way to turn them on
again. With one off, that recording is discarded without a question. The
question about unsent messages has no such box: it cannot be turned off.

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

## The other accounts

Exit closes every account, and each is its own process.
`client/main_window/exit_other_accounts.py` asks the running ones whether they
are recording (IPC command `recording`, answered with `recording_panels()`), off
the GUI thread, up to eight at the same time: 1.5 s at most for one that hangs,
after 1 s at most for the list of running accounts (a frozen process may hold
its lock; the exit then goes on without asking). One
question names every account that is recording; after "Discard and exit" they are
asked again, in case another one started meanwhile. Then the exit goes on with
the questions above, which are last because their answer is final.

An account that does not answer (still starting, already closing, a version
without the command) counts as not recording. The answer is of that moment: a
recording started in another account while this one's own questions are open is
not seen.

Closing only this account (Ctrl+F4, or its window) ends no other process, so
nobody else is asked. The exception is the Mac with an update waiting to install
when WinZapp ends: closing any account ends them all
(`macos/winzapp_mac/install_on_quit.py`), so `_closing_ends_every_account()` has
the others asked about first there too.

## Installing an update

It ends every account too, so it asks the same questions, with the same settings
(`client/update_questions.py`), whichever way it started: its prompt, a forced
reinstall, "Install now" or Help > "Install downloaded update". The moment is
after the download and its checks and before the first account is asked to quit,
because what counts is what is being recorded then. An install started by Exit is
not asked about again.

- "Cancel" ends the install, not the update: the package waits like one left with
  "Install later" (or for the next Exit, with "install when I exit" on).
- An install can fail after the answer, so this account's recording is discarded
  only once the installer is running (`_complete_install()`). The accounts that
  were already asked to quit are gone by then, as before.
- The question opens over the progress window, from its worker thread
  (`may_end_accounts()`), which waits for the answer. Whatever fails while asking
  answers "cancel", so the worker never waits for nothing.
- A background download that finishes, and Help > "Install downloaded update",
  still wait for this account's own recording first (`may_interrupt_now()`).
- In an app that is already closing nothing is asked.
- On the Mac, Sparkle's update window asks about the other accounts when Install is
  chosen, before they are closed. This account is asked about when it is about to
  end: at Ready to Install, or for an update already downloaded once the others have
  closed (the main window can be used until then). Cancelling that second question
  opens the closed accounts again, and Sparkle offers the update later. WinZapp's own
  Mac updater ends through the Exit command, so it asks there.

## What is not asked

- A Windows session end (no modal dialog may hold a logoff); the recording is
  lost there, as before.
- Quits WinZapp decides itself.
- Quitting from the Mac's Dock, which arrives as a session end.
- The unsent messages of the other accounts: they are lost without a question.
- A status (voice, photo, video or text) already posted and still uploading.
