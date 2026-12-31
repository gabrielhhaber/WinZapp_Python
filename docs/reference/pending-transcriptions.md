# The queue of the automatic transcription

The automatic local transcription (Settings > Local Transcription) runs one message
at a time from a queue in memory. This page says what enters it, when it waits, and
what survives a restart. Traps of the runs themselves: `docs/traps/transcription.md`.

| Module | Holds |
|---|---|
| `core/transcription/auto_queue.py` | who is eligible; the queue and what a run may answer |
| `core/transcription/pending_store.py` | the list kept for the next start |
| `core/transcription/gpu_gate.py` | whether the graphics card is busy |
| `core/transcription/queue_batch.py` | the model held and the progress said over a batch |
| `main_window/auto_transcription_queue.py` | the glue: ways in, resume, scan, account change |
| `main_window/auto_transcription.py` | one run, and storing its text |

Tests: `tests/test_auto_transcription_pending.py`, `tests/test_auto_transcription.py`,
`tests/test_transcription_auto_queue.py`.

## What enters

| From | Order | Bound |
|---|---|---|
| a message that arrives | first | 100 (`MAX_PENDING`); 100,000 while the queue waits for the card, or with "keep the queue" |
| the list of the last session | behind the arrivals | 100,000 |
| the button "queue audio with no transcription" | behind the arrivals | what the database holds |
| a status | with the arrivals | the arrivals' bound |

With "open conversation first", its messages go before all of them.

All ask `_auto_transcription_wanted_in()`: the conversation's choice, the locks, and a
model that keeps its results. It is asked again when the turn comes, and the message is
read again then, so one deleted, withdrawn or transcribed by hand meanwhile costs no
run. Only ids wait: the message itself is carried by an arrival with fewer than a
hundred arrivals ahead of it, which may not be in the database yet.

The key is the conversation's phone JID when it is known, and the message is looked for
under its `@lid` too.

## When it waits

| Answer of a run | Reason | What happens |
|---|---|---|
| `LATER` | the card is busy and the choice is to wait | to the front; tried again every minute, without end; said once |
| `LATER` | WhatsApp is offline | to the front; tried on reconnecting (or after 15 minutes) |
| `LATER` | nothing is set up (`SETUP_FAILURES`) | to the front; the queue pauses 15 minutes, or until Settings is applied |
| `LATER` | the message is not in the database during a full resync | to the front, until the first pass of the resync ends |
| `RETRY` | an arrival of the last 10 minutes is not in the database yet | to the end; given up after 3 tries, kept on the list |
| `RETRY` | not enough memory, no model fits | to the end; given up after 3 tries |
| `SKIPPED` | locked, gone, decided meanwhile | off the queue and off the list |
| none | done, no speech, or a failure of this message alone | off the queue and off the list |

A queue that waits runs nothing and releases a model it held.

**What "busy" is.** Free video memory below what the model needs (its file plus
working memory, never more than 85% of the card). With the model on "Automatic" the
question is about the model a free card would run (`idle_probe()`), because the
choice is made by the free memory: asked about the model chosen, a game had already
turned it into a smaller one, or moved it to the processor, and nothing waited. When
the card is not that short of memory, the automatic choice stands, be it a smaller
model or the processor, provided that model is installed; otherwise the one a free card
would run is tried. "Use the card anyway" does not make the automatic model bigger: it
runs what fits, if that is installed. A model this process holds on the card is not
another program: the same one is used again, and another gives its room back. Only NVIDIA cards are measured; any other is never busy.

## What survives a restart

With "keep the queue" on, `[jid, message id, time]` of each waiting message is kept
under `pending_auto_transcriptions` in the account's own `system_metadata`. Never the
message or its text.

- **Additions are written at once**, removals within 15 seconds (each write is the
  whole list). A removal lost to a crash offers the message again, and its turn finds
  it done.
- **A message leaves the list when its text is on disk**, behind that write on the same
  one-thread queue. A write that failed leaves it there.
- **An addition waits for a list that cannot be read yet**; it is not dropped.
- **Quitting** waits for the list within the 2 seconds the running transcriptions have
  (`_SHUTDOWN_JOIN_SECONDS`), not on top of them.
- **It is read once per session**, when WhatsApp is connected and the database is open,
  and again when Settings is applied. Unticking the option empties it.
- **Another account's list never reaches this one**: `clear_local_data()` empties the
  queue, cancels the run and resets the list (`_forget_auto_transcriptions()`). F5 keeps it.

## What is not kept

- **Statuses.** They expire in a day and are not in the message table.
- **A message given up for want of memory, or whose run raised**, leaves the queue but
  stays on the list, so the next start tries it again.
- **After F5**, a message the first pass of the resync has not brought back when its
  turn comes is taken for gone and leaves the list; the button finds it later.
- **An audio with no speech in it** has no record of having been tried, so the button
  offers it again. Media the cleanup removed, or whose link expired, is not offered.
- With the option off, everything that waits when WinZapp closes.
