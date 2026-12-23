# Deleting messages

One flow serves every way of deleting messages: the Delete key, the context
menu, the starred messages window, the data dialog's lists and a selection of
several messages. They all reach `DeleteFlowMixin._delete_messages()`
(`client/ui/conversation_panel/delete_flow.py`). Nothing else decides what a
delete means.

| Piece | Where | What it owns |
| --- | --- | --- |
| Rules | `client/core/message_delete_policy.py` | what each message allows, the dialog a set of messages gets, whether an answer still applies |
| Words | `client/core/message_delete_texts.py` | title, question, note and button labels |
| Dialog | `client/ui/conversation_panel/delete_dialog.py` | the one dialog, built from the plan |
| Flow | `client/ui/conversation_panel/delete_flow.py` | asking, checking again, carrying out, reporting |

Deleting a whole chat, clearing a chat's history, removing a downloaded file,
a status, a transcription or a starred mark are other operations with their
own code. They do not come through here and keep their own meaning.

## What a message allows

- **Everyone or me** (`EVERYONE`): my own sent message of any age, or another
  member's message when I am an admin of the group. Age never hides the choice
  (see "No age limit").
- **Only me** (`LOCAL`): another person's message in a private chat, another
  member's message when I am not an admin, any message of the chat with myself,
  a sent message without a server identifier, a group notice, a call record and what is left of a
  message that was already taken back (a second revoke could only fail).
- **Cancel sending** (`CANCEL_SENDING`): a message still in the send queue or
  being sent.
- **Drop the record** (`DISCARD_UNSENT`): a send that ended without a WhatsApp
  message (unconfirmed, or a reply whose quoted message was lost).

The chat with myself is recognised by the conversation (`_is_self_jid`, which
bridges phone and `@lid` forms), never by the message being mine.

## The dialog

- Every message allows "for everyone": the question, the two radio buttons
  ("Delete for me" selected) and Delete / Cancel.
- Otherwise a plain question and Delete / Cancel, Cancel being the default.
  When some, not all, of a selection could go to everyone a note says all of it
  is deleted only for the user. One message is never taken back from everyone
  while another of the same selection only disappears here.
- Only unsent messages: "Cancel sending and delete this message?". Unsent and
  sent together: one plain question that says the unsent ones will not be sent.
- A "also delete the media from your phone" box appears only when a message has
  media. With "Ask for confirmation before deleting messages" off and nothing
  to choose, nothing is asked.
- Delete has the same Alt letter in every variant (`delete_msg_confirm_yes`),
  Escape cancels, and Enter on a radio button or the box deletes (issue #1045).

## Checked again before it is carried out

The dialog runs its own event loop. When it closes the flow reads the rules
again (`still_valid_for()`): an answer for everyone needs every message to
still allow it, and a message the user asked to stop sending must still be
unsent. Otherwise nothing is deleted and the user is told
(`delete_changed_meanwhile`). A request is never turned into a different
deletion, and a second Delete while one is open does nothing.

## Carrying it out

- Alt+D deletes in every variant and every language, besides the Alt letter
  the translation gives the Delete button. It works only inside the open
  dialog (the hook is on the dialog), ignores a held key and ends the dialog once.
  No other control of the dialog may use the letter D in any language
  (tests/test_message_delete_single_owner.py).
- Rows that go "for me" leave the list together, once. A message taken back for
  everyone keeps its row and becomes "message deleted" only when WhatsApp
  confirms (`_apply_confirmed_revoke`).
- All requests of one delete run in one background thread. A refused revoke is
  not turned into a local delete.
- The result is spoken from the real counts: a failed revoke, how many of a
  selection went through, and the messages removed here that may still be on
  the phone (issue #1185). A single message that went through says nothing.
- An unsent message goes through `_cancel_pending_message()`: when the queue
  still owned it nothing is ever sent; when a worker already had it, the record
  is kept until the outcome is known and a delivered message is revoked (or
  restored if that fails). The send queue lives in memory, so an unsent message
  cannot be sent after a restart.

## Engines and limits

Both engines take the same request (`POST delete-message`, `onlyLocal`).
WPPConnect revokes another member's message when the account is an admin;
Neonize does the same (`neonize_bridge/message_rules.py`, `revocation_author`).
The group admin check is `MainWindow._am_group_admin()`: the participants the
chat carries, or the verdict recorded when the group was opened, which is
dropped when too old. Missing data means "not an admin".

## No age limit

"Delete for everyone" is offered for every sent message of mine, whatever its
age (a minute, a week, a year), in private chats and groups, and for an admin
removing another member's message. WinZapp does not decide that a request is
too late. WhatsApp's Help Center ("How to delete messages") speaks of two days
after the message was sent for the sender and for an admin; other figures
appear in beta reports. That limit belongs to the server and the other
devices, neither bridge enforces it, and a number the app cannot confirm must
not take a working option away.

What an answer means (`core/revoke_outcome.py`). Neither bridge can say that
the other devices deleted the message, and WhatsApp does not tell a sender that
a revoke failed. The states a delete for everyone goes through:

- **In progress** (`_delete_requested = "pending"`, "Deleting for everyone"):
  the request is on its way. A second request for the same message is not
  offered meanwhile (the policy answers "only me" for it).
- **Sent** (`"sent"`, "Delete requested, not confirmed"): the bridge accepted
  the request. WPPConnect answers `isRevoked: true` with `sendMsgResult: OK`;
  Neonize's request was acknowledged by the server. The message keeps its
  content, nothing is called deleted, and the user hears "Delete request sent.
  Deletion for everyone could not be confirmed."
- **Confirmed**: the revoke arrives back as an event or in a sync
  (`MainWindow._apply_remote_revoke`). Only then the row becomes "message
  deleted" and the flag goes.
- **Refused**: an error status, or WPPConnect answering 200 for what it could
  only delete for the account (`isRevoked: false`, which it does for a message
  that is not the account's own when the account is not an admin), or a
  `sendMsgResult` other than OK. The row stays unchanged and the user is told.
- **Not known**: no answer (timeout, connection lost). The request may or may
  not have gone out; it is never repeated on its own, the row stays unchanged
  and the user is told that the outcome is not known and to check the chat.

The state is shown the same way everywhere: the row text, its status in the
WhatsApp-style layout and what the screen reader reads all come from
`core.message_stage` (`status_delete_pending`, `status_delete_requested`). The
"sent" state is stored with the message, so it survives reopening the
conversation and a restart; a sync that brings the original message back
without the flag shows it as an ordinary message again, which is the truth the
server gave. No timer or poll is involved: an unconfirmed request waits for the
revoke to come back, or for the user to look.

## Admin deleting another member's message

When the account is an admin of the group and the message is not its own, the
dialog offers the same two choices as for an own message: "Delete for me" (the
default, removes it only here) and "Delete for everyone". Nothing is chosen for
the user, and "for everyone" is never the default. A non-admin gets a plain
confirmation. Admin status is never assumed: `_am_group_admin()` answers false
when the participants or the recorded verdict are missing or stale, and the
check runs again after the dialog closes, so an admin who lost the role while
it was open gets "delete_changed_meanwhile" and nothing is sent.

Requests. WPPConnect: `POST delete-message` with `onlyLocal: false` runs wa-js's
`deleteMessage` with revoke, which WhatsApp Web turns into an admin revoke for
another member's message. Neonize: the same route calls
`Session.delete_for_everyone`, which signs the revoke with the message's author
(`revocation_author`) through `client.revoke_message(chat, author, id)`; it
returns false when the message is someone else's outside a group or the author
is unknown. Both answer success when the request was sent, not when WhatsApp
applied it. A group's owner is an admin for this purpose; no other distinction
is made.
