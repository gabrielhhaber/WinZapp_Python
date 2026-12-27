# System notifications and the two platforms

Two standing rules for the code that talks to the operating system, written
from the work on read notifications (`docs/reference/notification-lifecycle.md`).

## A notification has a whole life, defined with the feature

A feature that posts a system notification answers all of this in its change,
in code and in its tests, not later:

- When it is created, and what it is tied to (account, chat, message).
- When it is updated, and that an update does not replay a sound, steal focus
  or make the screen reader speak again.
- When it is removed: read here, read on another device, deleted, revoked,
  expired, the chat cleared or deleted, logout. Removal goes through the one
  service (`core/notification_ledger.py`, `NotificationManager`), never a new
  cleanup in each menu, dialog or event handler.
- How a duplicate is avoided, and how a notification for something already read
  is never shown (the read can arrive before the notification is displayed).
- How the state is brought in step after a sync, a reconnect, a restart or a
  wake, without a timer: event driven, with one bounded reconciliation.
- How the resources are freed: no entry outlives its notification, the record
  is bounded, and nothing keeps a reference to a window or a message object.
- What happens on every supported platform, as below.

A notification identifier or tag carries no message text and no phone number
beyond the chat key the app already uses.

## A change to shared behaviour is checked on Windows and on macOS

When a feature exists on both platforms, a change to it covers both: one shared
rule (a plain function with a direct test) and one thin adapter per platform
(`client/` for Windows, `macos/winzapp_mac/` for the Mac). Do not write the
decision twice. Before finishing, ask for each platform: does this apply, is
the adapter changed, is the contract test (`tests/test_macos_layer_contract.py`)
still right.

A platform that cannot do something says so in the code and in the reference
doc of the feature (for example: a Windows toast carries no chat, so leftovers
of an earlier run are only removed when nothing at all is unread). A Mac adapter
is tested with a fake center in `macos/tests/` (it runs on a Mac only); say in
the PR which parts were never run on a Mac.
