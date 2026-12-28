# Message notifications: when they go

A notification for an incoming message is removed as soon as WinZapp knows the
chat has no unread message left, however that became known. The rule is in
`client/core/notification_ledger.py`, the removal in
`NotificationManager` (`client/core/notification_manager.py`) and, on the Mac,
`macos/winzapp_mac/notify_mac.py`; the glue to the window is
`client/core/notification_sync.py`.

## How a received message becomes a sound, a spoken line and a banner

Everything after the message is stored is decided in one place,
`IncomingNotificationMixin._notify_incoming()`
(`client/main_window/incoming_notification.py`), whichever path found the
message: its live event, or the same event arriving after a sync stored the
message a moment earlier (`redelivery_is_news()` in
`client/core/notification_decision.py`). The pure rules are in that module; the
platform parts stay with their owners: the banner and the background sound are
`NotificationManager`'s, the sound is `core/sound_system.py`'s, speech goes
through `MainWindow.speak_output`. Do not add a second place that asks the same
question.

Whether WinZapp is in front is one function, `window_is_active()` in
`core/conversation_view.py` (not hidden to the tray, shown, not minimized, has
focus), with `open_chat_matches()` for the chat open on screen. Incoming messages,
edits and reactions all use them; the typing indicator and group activity lines use
`window_is_active_and_running()`, the same answer once the app is not closing.
`away.py`, `presence_visibility.py` and the message unread count ask something
different (no focus test, or a personal-chat reader) and keep their own.

The window state decides the route:

- In front, the chat open on screen: the current-chat sound and speech, no banner.
- In front, any other chat: the foreground sound and speech, no banner. A muted
  chat (bar a reply or mention), a locked chat that is not the open one for an
  edit or a reaction, and an archived chat that is not on screen stay silent
  (the latter unless Settings > Notifications > Archived chat notifications says
  otherwise: `core/archived_notifications.py`).
- Not in front (background, minimized, in the tray, or the chat open in a window
  without focus): the background sound and the banner. The chat being open
  behind another window never makes it "the one being read": only
  `conversation_in_view()` and a window that is shown and active do. A chat that
  was closed has no conversation, so the 60 seconds its rows are kept
  (`closed_release.py`) change nothing here.

A silent outcome is always one of these reasons, in this order of asking:
`NOT_LIVE_YET` (no live event is handled before the first sync; it is kept and
handled again when that starts, `core/early_live_events.py`),
`ALREADY_NOTIFIED` (decided once for that chat and id; the last 512 are
remembered), `STALE_MESSAGE` (sent more than a minute before the connection
began), `MUTED_CHAT_KEPT_SILENT` (muted, and kept silent even when open),
`MUTED_CHAT`, `ARCHIVED_CHAT`, `LOCKED_CHAT` (edits and reactions),
`BACKGROUND_NOTIFICATIONS_OFF`, `BURST_LIMIT` (per chat, Settings > General,
default 3 a second), `WINDOWS_DO_NOT_DISTURB` (sound and speech only). After the
decision the banner stage adds `READ_BEFORE_SHOWN` (the chat was read while the
notification waited), `SILENCED_WHILE_QUEUED`, `NO_SOUND_FILE` and
`SILENT_SOUND_EVENT` (the sound is off, is the virtual buffer's own, or the burst limiter gave this chat a banner without sound).
Reactions and edits have their own sound events and share one mute, lock and
archive rule (`alert_silence`); a reaction does not go through the burst limiter,
an edit does. Calls have their own rules.

The channels are independent. `NotificationManager._dispatch()` asks for the
sound first (`_play_sound`, on the main thread) and only then builds the banner,
so a banner that cannot be built, or no toast system at all, never takes the
sound with it; the spoken fallback speaks when no banner was shown. Windows'
Do Not Disturb is answered once per notification, at the top of `_dispatch()`.
It silences what is WinZapp's own, the sound and the spoken fallback, and
nothing else: the banner is still handed to Windows, which decides what to show
(Priority only, Alarms only and Focus rules are its to apply) and keeps it in
the notification centre. So a wrong reading costs a sound, never a whole
notification. The virtual buffer, edit and reaction alerts ask Do Not Disturb
for their own paths; the virtual buffer, when "show toasts" is on, still hands
its silent banner to Windows. A worker thread that meets an error logs it and goes on.

Edits and reactions share one mute, lock and archive rule with each other
(`notification_decision.alert_silence`); new messages keep theirs
(`background_silence`, `foreground_silence`), because a reply or a mention breaks
through a mute for a message and not for an edit or a reaction.

What was decided is also written into the stored message (`_notice_decided`, set by
`DECIDED_FLAG`), so a message replayed after a restart is not announced a second
time and no list of ids grows anywhere.

Coalescing (`_coalesce_pending`): a queued notification is replaced only by a
newer one of the same chat, within the queue plus a 0.2 second settle window. The
notifications of other chats wait their turn, each with its banner and sound.
What reaches the queue is bounded before it by the burst limiter
(`core/notification_burst.py`, added for a reconnect that replayed 212
notifications in 13 seconds). It is per chat and per kind of chat. Each chat gets
the configured number per second (default 3, refused attempts counted). The
first notification of a chat in a window is held back by no other chat, up to
twice the limit of such chats, and everything together stays under five times
the limit. Past that, a chat that has not yet been announced in the second still
gets its banner, silent (no sound, no speech), up to twenty a second (in a
crowd, below, twenty in ten seconds); only after
that is a notification refused. Groups and private chats have separate
allowances, so a hundred busy groups never use up what a private message is
owed. Only the chats seen in the last second are remembered (at most 256).

A one-second window cannot see a flood spread over several chats (8 or 60 of
them at 16 messages a second each stay under their own limit), so a kind of chat
is also *crowded* while more than 15 of its messages (or five times the limit,
if larger), from three chats or more, arrived in the last ten seconds with no
quiet second between them. Only messages within their chat's own limit count,
and one or two busy conversations are never a crowd. A crowded kind makes no sound or speech, the open chat included;
chats get one silent banner each, up to twenty in ten seconds. A silent
banner mark lasts one second, and its follow-up banners count against the
ceiling. Every
message is stored and counted, and a refused notification is `BURST_LIMIT` in the
log.

`_notice_decided` on a stored message means "a decision was taken for it": announced,
silenced on purpose, or refused by the burst limiter. A technical failure after
the decision (a banner Windows refused, a sound the audio engine refused) is not
told apart in the record: it is in the log (`TOAST_FAILED`, `SOUND_PLAYBACK_FAILED`),
the spoken fallback and the sound retry already cover it, and it is not retried,
so a replay can never announce a message twice. An exception while deciding, before
anything was handed over (no sound, speech or banner started), is different: `_notify_incoming`
takes the mark and the remembered id back, logs `decision failed`, and the redelivery of
the same message (the sync's copy, a replay after a restart) announces it once. The mark is
set before the decision on purpose: the stored record must carry it from the first save, or a
restart between the save and the decision would announce twice. It is not a promise that something was heard, and a sync carries
it over to the server's copy (`carry_over_decided`). It is a local marker like
`_edited`; no code path found sends a stored record to a bridge as it is, and updates keep fields that start with an underscore.

"Stay online" (#1159) reads every chat while the computer is in use, so a
message for a closed chat is marked read at once
(`MESSAGE_MARKED_READ reason=STAY_ONLINE_COMPUTER_ACTIVE`). The read is made
before the notification is queued, so the banner and the sound still happen, as
the issue asked; only a read that comes after the queueing (the chat read on the
phone, or in WinZapp) drops the notification (`READ_BEFORE_SHOWN`).

### Reading log.log

Every line has the shape `[notif] EVENT id=<six hex> reason=<CODE> key=value`.
The id is a checksum of the message id, the same in every stage and for a
message seen twice; it is not the message id. Nothing in these lines is a JID,
a name or a text. Searching `id=` of one message gives its whole trail:

- `NOTIFICATION_SUPPRESSED reason=...` the message made no notification, and why.
- `NOTIFICATION_DISPATCHED route=...` a route was chosen (open_chat,
  other_chat_in_front, background toast, speech only, sound only).
- `SOUND_SKIPPED`, `SOUND_PLAYBACK_STARTED`, `SOUND_PLAYBACK_FAILED`: the audio
  engine accepted the stream, or refused it. BASS says no more than that:
  "started" is not a proof that anything was heard.
- `TOAST_FAILED reason=...` no banner; the spoken fallback follows.
- `[quiet_hours] state changed: suppressing=... wnf_profile=... shell_state=...`
  the Windows readings behind Do Not Disturb, once per change. `wnf_profile` is the
  undocumented WNF value (0 off, 1 Priority only, 2 Alarms only, by community
  reverse engineering) and `wnf_stamp` how many times Windows published it.
  `shell_state` is SHQueryUserNotificationState, which does not report Focus
  assist or Do Not Disturb at all (its quiet time is the first hour after a first
  sign-in); it is logged for context and does not overrule WNF.
- `[sound_system] PLAY_FAILED` / `PLAY_RETRY_FAILED`: a stream could not play;
  it is replayed on a new one, also inside the recovery's cooldown.
- `[notif-timing] id=...`: time queued, time dispatching, and the outcome
  (`toast_shown`, `silenced`, `no_toaster`, `toast_failed`, `sound_only`).
  Its old wording said "on screen" even when Do Not Disturb had dropped the
  notification.

`SPEECH_REQUESTED` / `SPEECH_SKIPPED` cover the spoken fallback. The RECEIVED and SOUND_REQUESTED lines are DEBUG: they cost nothing at INFO.

### Differences between platforms and engines

The decision is the same for the WPPConnect and Neonize engines: both deliver
the same canonical message to `on_new_message`. On Windows the banner and the
background sound are WinZapp's (`ToastAudio(silent=True)`, the sound played
through BASS). On the Mac `notify_mac.py` is the adapter of the same manager
interface (`send`, `send_sound_only`, `_play_sound`), with the same order (sound
first, then banner) and the same Do Not Disturb rule; the decision above runs
unchanged, and what the user hears from the system itself there has not been
observed on a Mac.

## Why read notifications stayed

- Reading a chat in WinZapp called `clear_for_chat`, but a read on the phone
  or another linked device only changed the chat's count: nothing removed the
  notification.
- On the Mac `clear_for_chat` did nothing at all (the Mac adapter replaced
  the Windows removal with an empty function).
- Windows kept one toast for the whole app (one tag, one group), so the toasts
  of other chats did not exist to be removed, and a toast of an earlier run
  could never be tied to a chat.

## How WinZapp learns a chat was read

Both bridges answer with the same `chats-update` event that carries
`unreadCount` and `previousUnreadCount`:

- WPPConnect: the unread count of the WhatsApp Web store changing.
- Neonize: a read receipt from the account itself (`read_on_another_device`)
  and the app-state `ChatMarkAsReadEv`, both announced by `announce_read` in
  `neonize_bridge/server.py`.

These events carry a count or a read boundary, not the ids of the messages
read, so the client never guesses which message was read from a smaller count.
A chat keeps one notification, for its newest message. It stays while the chat
has unread messages and goes when the count is zero. The count the client
trusts is the reported one (`chat_is_read`): a count not yet synced is unknown,
never read. A newer message after a read registers a new notification, so an
older read can never hide it.

A notification made while the chat's count is zero (the chat is open on screen
but another program has focus, so the app deliberately does not count the
message) is not retired by a local zero: a zero that carries no information (a
load-time zero, a rebuild, a sync that counted nothing) leaves it. A zero that
fell from a positive count on another device (`_remote_read_confirmed`) is a
reliable read, and removes it even though WinZapp has no focus. So with the chat
open, WinZapp in the background, a message arriving and the phone reading it,
the notification goes. The post-sync sweep never removes such a notification
by the count (it is excluded from the read set), only an explicit or confirmed
read does. Open does not mean read, and read does not mean open.

## The paths that reach the service

- `on_chat_unread_update` (a read on another device arrives): the chat's
  notification is removed at once.
- `_apply_chat_lists` (every merge after a sync, a reconnect, a restart):
  `reconcile_notifications` retires every notification whose chat is read or
  gone. It costs one lookup per live notification and returns immediately when
  there is none.
- `mark_conversation_as_read` (a read in WinZapp, one chat, several, all).
- Right after a sync round settles: reconcile, then the sweep by identifiers.
- A message that is revoked by its sender, deleted by an admin, deleted here
  or expired (`_apply_remote_revoke`, `remove_messages_by_id`,
  `_remove_expired_group_messages`) takes the notification away if it is the
  message the notification shows (`retire_message_notifications`), even when
  other messages of the chat are still unread: the text must not stay in the
  notification area. The delete flow itself is not duplicated; these three
  places are where it removes messages from the store.
- `_on_disconnect` with `wipe=True` (a confirmed logout): this account's chat
  notifications go (its own group on Windows, its own identifiers on the Mac),
  never another account's, an independent process's or the update notice. A
  session that merely could not be resumed (`wipe=False`) keeps them; the next
  sweep retires what turns out to be read.
- A notification still queued when its chat is read is never shown (the worker
  checks the ledger), so a message read on the phone while WinZapp was offline
  does not pop up again after the reconnect.

No timer, no polling: with no notification on screen nothing runs. The one
delay is the chat list's own rebuild (about 300 ms, held longer during a
backlog flood); the read-on-another-device event removes the notification
directly and does not wait for it.

## Not covered by the unread count

Reactions and edits are about something other than an unread message, so they
are not tied to the count and are not removed by a read. Missed calls, update
notices and errors are not chat notifications and are never touched (the Mac
logout removal only removes notifications that carry a chat as their thread).
Manual "mark as unread" sets the count to one and does not bring back an old
notification. Dismissing a notification by hand does not mark anything read;
the next message of that chat simply shows a new one.

## Windows: one toast per chat

Earlier there was exactly one toast (the last), so with chats A, B and C the
notification area held only C. Now each chat has its own toast, replaced by
that chat's next message: 3 chats leave 3 toasts, 10 leave 10, 50 leave 50
(Windows itself keeps only the newest ones in the notification area, about 20
per app, and drops the oldest; the ledger holds up to 512 and the rest is found
by identifier, see below). To keep the old guard against banners piling up on
screen, the banner popup of the previous toast is hidden (`ToastNotifier.hide`)
before a new one shows: that dismisses the popup only, the toast stays in the
notification area. Messages that arrive in a burst are still coalesced by the
worker.

Identifiers (`client/core/notification_ids.py`): the tag is `wz` plus 32 hex
characters of an HMAC-SHA-256 of the chat key, the group is `wzg` plus 16 hex
characters, both keyed with a random per-account secret stored in
`notification_secret` in the account's data folder. They are the same after a
restart, so a toast of the last run is found by its tag. No phone number, JID
or text is in them (they are readable by any program of the user), and two
accounts have different groups, so one account never touches the other's
toasts. The secret is not a credential; if its file cannot be written the
identifiers only last for the run. If the file is damaged or deleted, a new
secret is made and the toasts of the old one (another group, other tags) can no
longer be tied to a chat: they are left alone, never removed as unrelated, and
stay until the user dismisses them or Windows drops them. This is a known
limitation of keeping the identifiers private.

Removal runs on the toast worker thread only (the WinRT objects stay on one
thread, the window thread never waits): `remove_grouped_tag` of that chat's tag
plus hiding its banner. After a restart, `_sweep_system_notifications` reads the
system history once, and removes the toasts of this account's group whose tag
belongs to a chat that is now read; it does not depend on the other chats being
read: with A, B and C notified, WinZapp closed, A and B read on the phone, the
next launch removes A and B after the first sync and keeps C. The single toast
of an older version (tag `winzapp_active`) is removed only when nothing is
unread, because it cannot be tied to a chat. The sweep is queued once at a time
(`_sweep_pending`), after a sync and when the ledger overflowed.

A chat the ledger no longer knows (the 512 cap pushed it out) is still cleaned:
its key is remembered (bounded to 2048 keys, a key costs nothing), its read is
carried out by tag once, and the overflow itself triggers one sweep by
identifiers, after which the keys that sweep covered are forgotten. A read of a
chat that was never known costs nothing, so a sync that reports zero for
thousands of chats makes no system call per chat.

### Partial read

When 14 of 15 unread messages are read, the toast stays but its count line is
updated in place: `update_with_tag_and_group` with a `NotificationData`
carrying only the changed text (a sequence number that always grows, see
`_next_sequence`), so no banner, no sound and no focus change. The number of the
text element that holds the count line is recorded with the notification (3 with
a body, 2 for a reply, whose whole sentence is the title). It is applied
only when the count decreases to a nonzero value; a larger count is a new
message and shows normally. The partial-update semantics follow Microsoft's
documentation and have not been confirmed on a live toast in the session that
wrote this. If Windows refuses (the toast was already dismissed), nothing
happens and nothing breaks.

### Limits that are the platform's

- A toast of an earlier run is still clickable, but its reply and reaction
  handlers lived in the old process (`windows_toasts` registers them on the
  in-process notification object only), so clicking it brings WinZapp up
  without opening the chat. The toast's launch argument already is its private
  chat tag, but whether Windows delivers it to a newly started unpackaged
  process needs a COM activator or a registered protocol (a registry change)
  and could not be verified here, so nothing was built on it. Restoring reply
  and reactions would need the same activator; it is not worth an
  architectural change. The old design removed the toast at startup, so this is
  the cost of keeping the unread chats' toasts across a restart.
- Windows has no API to remove one message out of a toast; a partly read chat
  keeps its newest message's text.
- Whether the Windows notification area holds more than about 20 toasts of the
  app is the system's decision.

## macOS

One notification per chat. Its identifier and thread are the same private tag
as on Windows (a keyed hash, see `notification_ids.py`) and its `userInfo`
carries the account's group, so one account never removes or sweeps another
account's notification, even for the same group chat. It is removed with
`removeDeliveredNotificationsWithIdentifiers` and
`removePendingNotificationRequestsWithIdentifiers`. After a sync the delivered
notifications are listed (`getDeliveredNotifications`) and exactly those of this
account whose chat is read are removed, whether or not other chats are unread.
Logout removes this account's chat notifications only; the update notice and
notifications of an older build (raw chat identifier, no account) are left until the user dismisses them: a one-time cost of the upgrade. Clicking a
notification of an earlier run works on the Mac (the delegate receives its
`userInfo`), unlike on Windows.

A partly read chat is **not** refreshed on the Mac: posting the notification
again under the same identifier can show a banner, play a sound or be announced
by VoiceOver, and a silent update cannot be guaranteed without a Mac to test on,
so the count line stays until the chat is read or its next message replaces the
notification. The logic is in `macos/winzapp_mac/notify_center.py`, which
imports nothing from the Mac, so `tests/test_notify_center.py` runs it with a
fake center on Windows too. **Never run on a Mac in the session that wrote
this**: the real UserNotifications behaviour and VoiceOver are to be checked by
hand (`rucno-testiranje`, tests 20 to 32).

## Where focus lands after a click

A click on the body of a toast opens the chat and ends on the message the toast
was made for. The identity is the message id of the key the toast captured
(`core/notification_target.py`), never a row number, text or time: one toast
exists per chat and a newer message replaces it, so a click means the message
its toast shows. A key of another chat is ignored (the same chat is decided by the window's own
identity rules, `_chat_jids_equivalent` and `same_chat`: `@c.us`, the `@lid`
bridge, the Brazilian 8 and 9 digit forms; a similar number is never enough),
and a locked chat's toast
carries no key at all, so nothing of it is pointed at.

The key travels `_do_open(jid, msg_key)` (Windows and `notify_mac.py`) to
`navigate_to_conversation_jid(jid, name, focus_message_id)` and on to
`navigate_to_conversation(..., focus_message_id=)`. The panel records one
request per opening (`message_locate.py`) and serves it in the same
`wx.CallAfter` slot that applies "focus on open", so the opening itself never
applies the generic focus before or after it. (Bringing the window back with a
chat on screen queues `_focus_after_restore()`, which is not part of the opening
and can put focus in that chat first.) The row is found by id, in the loaded list
or, for an older message, read from the account database on a background thread
and added to the list (the same locator the bookmarks use). The answer is
dropped when the user opened another chat, another request replaced this one,
the app is closing, a dialog of the app has the keyboard, or the user moved the
keyboard, typed or moved in the list meanwhile. These apply to the background
read; a row already in the list is focused at once. A message that is
gone or unreadable leaves the normal "focus on open" in place. The unread
separator is never a target because only ids are looked up, and focusing a message
below it does not count as having read past it: the next message still adds to it.

A reaction and an edit go to the message reacted to or edited. Their key travels
as `focus_key`, apart from `msg_key`, which also puts the reply box and the quick
reactions on the toast.

Limits: a toast of an earlier run on Windows has lost its handlers (see above),
so it opens nothing and focuses nothing; on the Mac its `userInfo` still holds
the key, so a click focuses the message. Not changed: when notifications are
sent or removed, sound, Do Not Disturb, limits, grouping, unread counts,
privacy, reply and react.

## Other limits that are intended

- A notification of a chat that disappears from the chat dictionary for good
  (deleted, left) is removed. A chat that moves between its `@lid` and phone
  keys is reported by the merge paths (`rename_chat_notification`), so the
  notification follows it, and a toast made under the old key is still removed.
  The moves are remembered for this run only: after a restart, a toast made
  under a key the chat no longer has stays until the user dismisses it.
- Only the banner of the last toast shown is dismissed before the next one.
  Another chat's unread toast is then shown again without a banner, in case
  Windows drops a dismissed banner from the notification area too (to be
  confirmed on a real machine).
- Late and reordered events: each registration has a sequence number and an
  older removal only removes the registration it was decided for, so a read
  event can never remove the toast of a message that arrived after it. A count
  not yet synced is never read.

## How a reply to the user reads

A reply to a message of the user's is one sentence, not a prefix before the
name: "Danijela replied to you: text" (the catalog entries
`notif_replied_to_you` and `notif_replied_to_you_text`, each a complete
sentence with `{name}` and `{text}` so a language can order the words; the
Polish, Czech and Arabic wording is a noun phrase so it needs no gender of the
sender). It is built in `format_notification_title` and
`format_notification_message` and used by the toast, the spoken fallback and the
"other conversation" announcement; edits and reactions leave the relation out.
The text is in the title and the body is empty, and the toast then has no
empty text element (an empty one is not added); the number of the element that
holds the unread count is kept with the notification. The empty element was
ruled out as the source of the stray full stop: the three lines of the earlier
toast had none either. Privacy: the text goes into the title only at the "full" level
(`background_message_content`, `spoken_other_conversation`). At "name" a reply
is the sentence without the text and the body is the neutral line; at "sound"
there is no notification; the spoken fallback and the other-conversation line
without the body never contain it; a locked chat keeps its count-only wording.
Tests cover private chats, groups, plain messages, attachment labels and the
announcements. A very long, multi-line or Unicode text is passed whole: WinZapp
cuts nothing (so no character can be cut in half), and Windows clamps what the
banner shows of a long title; whether a screen reader still reads all of it was
not verified, and a text beyond the toast payload limit makes the toast fail
and falls back to the spoken announcement, as a long body always did.
Edits and reactions are not affected. What WinZapp does not control: the full stops a screen reader puts
between a toast's text lines, the "Received at" time Windows adds, and the
extra stop seen before it, since none of WinZapp's three text lines contains one.

## Measured

Retiring N read notifications (one call to `reconcile_notifications`, a stub
manager, no OS call, 1000 or 5000 chats in the dictionary): 1 in about 8
microseconds, 10 in 34, 100 in 0.3 ms, 512 in 1.6 ms; with nothing to retire
and 512 live, 0.3 ms; the empty call 0.5 microseconds. The chat count makes no
difference. The sweep builds a set of the read chats on the window thread (0.2 ms
for 1000 chats, 1.1 ms for 5000) and hashes them on the worker (4 ms and 20 ms).
Own processing is well inside 100 ms; the OS removal itself and the WhatsApp
sync delay were not measured (they need a live account). No timer or thread runs
while nothing is shown.

## The replacement audio stream

When a sound fails to play, `Sound.play` opens a new stream on the same file
(`SoundSystem.hold_retry_stream`). It is kept in one slot, and whoever takes it out of
the slot owns it and frees it, once (`_take_retry_stream`, `_free_once`). The slot
is swapped under a short lock that is never held across a BASS call, so the GUI
thread, a device change and the shutdown thread cannot take the same stream. After
the free the handle is zeroed, because `sound_lib`'s `Channel.__del__` frees the
handle once more when the object is collected; on handle 0 that fails harmlessly
instead of freeing a stream BASS has numbered the same since. The stream is released
when a newer one replaces it, when its sound has ended (checked at the next sound),
before `BASS_Free()` in `_reinit_output_device`, and at shutdown
(`window_lifecycle.py`). At most one is held.

Rule: moving to a message always goes through its message id (`key.id`) in
the chat identified with the window's own JID rules, never through a row
position or a similarity of phone numbers.
