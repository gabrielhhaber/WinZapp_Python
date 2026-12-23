"""What deleting messages can mean, decided in one place.

Every way of deleting messages (the Delete key, the context menu, the starred
messages window, a mass selection) asks this module what each message allows
and what one dialog serves the whole set. The dialog and the code that carries
the deletion out only read the answer; they do not decide it again.

A message is one of five kinds (`DeleteKind`):

- ``EVERYONE``: its sender may take it back from everyone's chat, so the user
  may choose between "for me" and "for everyone". My own message of any age, or
  another member's message when I am an admin of the group.
- ``LOCAL``: only "for me" exists. Another person's message in a private chat,
  another member's message when I am not an admin, any message of my own chat
  with myself (WhatsApp's revoke is a no-op there, issue #73), a group notice, and what is left of a message that was already
  taken back (a second revoke would only fail).
- ``CANCEL_SENDING``: still waiting in the send queue or being sent. Nothing
  exists on WhatsApp to take back; the send is stopped (or, when a worker
  already owns it, revoked once it arrives).
- ``DISCARD_UNSENT``: a send that already ended without a WhatsApp message
  (unconfirmed, or a reply whose quoted message was lost). Only the local
  record goes.

Pure logic, no wx: the rules are tested without a window.
"""

from dataclasses import dataclass
from enum import Enum

from core.revoked_record import is_revoked_record
from core.system_record import is_system_record
from core.reply_failure import is_missing_quote_failure

# There is deliberately no age limit here. WhatsApp limits how long a message
# can be taken back, but the figure is not stable or documented for every
# client (two days in the Help Center, other figures in beta reports), neither
# bridge enforces it and the server has the final word. A message of any age
# keeps "Delete for everyone"; a request the server refuses is reported as
# refused and never turned into a local delete.



class DeleteKind(str, Enum):
    EVERYONE = "everyone"
    LOCAL = "local"
    CANCEL_SENDING = "cancel_sending"
    DISCARD_UNSENT = "discard_unsent"


class DialogKind(str, Enum):
    CONFIRM = "confirm"                  # Delete / Cancel
    CHOOSE_SCOPE = "choose_scope"        # for me / for everyone, Delete / Cancel
    CANCEL_SENDING = "cancel_sending"    # every message is still being sent


@dataclass(frozen=True)
class DeleteContext:
    """What is true of the open conversation, read once for the whole set."""
    is_self_chat: bool
    is_group: bool
    am_admin: bool
    revoking: frozenset = frozenset()   # ids with a delete for everyone on its way


@dataclass(frozen=True)
class DeletePlan:
    """The one dialog and the one action a set of messages gets."""
    kinds: tuple                 # DeleteKind of each message, in order
    dialog: DialogKind
    count: int
    everyone_count: int          # messages that could be deleted for everyone
    sending_count: int           # messages still waiting or being sent
    partial_everyone: bool       # some, not all, can go to everyone

    @property
    def can_choose_scope(self) -> bool:
        return self.dialog is DialogKind.CHOOSE_SCOPE


def classify_message(msg: dict, ctx: DeleteContext) -> DeleteKind:
    """The kind of delete *msg* allows in the conversation *ctx* describes."""
    local_id = str(msg.get("_local_id") or "")
    if local_id and msg.get("_local_pending"):
        return DeleteKind.CANCEL_SENDING
    never_got_an_id = local_id and (msg.get("key") or {}).get("id") == local_id
    if local_id and (msg.get("_send_unconfirmed") or is_missing_quote_failure(msg)
                     or never_got_an_id):
        return DeleteKind.DISCARD_UNSENT
    if ctx.is_self_chat or is_revoked_record(msg) or is_system_record(msg):
        return DeleteKind.LOCAL
    if not (msg.get("key") or {}).get("id"):
        return DeleteKind.LOCAL     # no server identifier: nothing to take back
    if (msg.get("key") or {}).get("id") in ctx.revoking:
        return DeleteKind.LOCAL     # a delete for everyone is already on its way
    if (msg.get("key") or {}).get("fromMe", False) or (ctx.is_group and ctx.am_admin):
        return DeleteKind.EVERYONE
    return DeleteKind.LOCAL


def plan_delete(msgs, ctx: DeleteContext) -> DeletePlan:
    """The dialog and the action for deleting *msgs* together.

    "For everyone" is offered when at least one message allows it: the ones
    that do are taken back from everyone and the others are deleted only here
    (unsent ones are cancelled), which the dialog says."""
    kinds = tuple(classify_message(m, ctx) for m in msgs)
    count = len(kinds)
    everyone = sum(k is DeleteKind.EVERYONE for k in kinds)
    sending = sum(k is DeleteKind.CANCEL_SENDING for k in kinds)
    if everyone:
        dialog = DialogKind.CHOOSE_SCOPE
    elif count and sending == count:
        dialog = DialogKind.CANCEL_SENDING
    else:
        dialog = DialogKind.CONFIRM
    return DeletePlan(
        kinds=kinds, dialog=dialog, count=count, everyone_count=everyone,
        sending_count=sending,
        partial_everyone=0 < everyone < count,
    )


def still_valid_for(chosen_everyone: bool, before: DeletePlan,
                    after: DeletePlan) -> bool:
    """Whether what the user confirmed can still be carried out.

    The dialog runs its own event loop, so a message may have been sent, taken
    back, or lost the sender's right to be deleted for everyone by the time the
    user answers. With a "for everyone" answer the messages that allow it must be
    exactly the ones that did (a revoke cannot be undone, so none is added
    either), and a message the user asked to stop sending must still
    be unsent: once it is on its way there is nothing to cancel. Nothing is ever
    turned into a different deletion without asking."""
    if chosen_everyone and any(
            (was is DeleteKind.EVERYONE) != (now is DeleteKind.EVERYONE)
            for was, now in zip(before.kinds, after.kinds)):
        return False
    for was, now in zip(before.kinds, after.kinds):
        if was is DeleteKind.CANCEL_SENDING and now is not DeleteKind.CANCEL_SENDING:
            return False
    return len(before.kinds) == len(after.kinds)
