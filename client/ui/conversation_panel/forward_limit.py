"""The forward dialog's recipient limit: five chats at a time, like WhatsApp.

WhatsApp lets a message go to at most five chats in one forward and does not
let a sixth be ticked (https://faq.whatsapp.com/1053543185312573). WinZapp had
no limit: Ctrl+Shift+Space ("select all") in the forward dialog sent a video to
every contact of a user, who then lost the account to WhatsApp's anti-spam
system. The rules below are pure so they can be tested without a window; the
dialog (forwarding.py) keeps the wx work: the alert, the sounds, the repaint.

Never trim a selection to "the first five": a blocked selection selects
nothing, so the user always knows exactly who will receive the message.
"""

#: Most chats a single forward may reach. Fixed on purpose: it is WhatsApp's own
#: rule, and a setting to raise it would bring the risk back.
FORWARD_MAX_TARGETS = 5


def can_toggle(selected: set, jid: str) -> bool:
    """Whether Ctrl+Space / Space on *jid* may go ahead.

    Deselecting is always allowed; selecting is allowed only while there is
    room, so at the limit the other rows become unselectable until one is
    deselected.
    """
    if jid in selected:
        return True
    return len(selected) < FORWARD_MAX_TARGETS


def can_select_all(selected: set, jids) -> bool:
    """Whether selecting every one of *jids* on top of *selected* stays within
    the limit. Backs Ctrl+Shift+Space and Shift+Home/End: either everything
    fits or nothing is selected."""
    return len(set(selected) | {j for j in jids if j}) <= FORWARD_MAX_TARGETS


def targets_within_limit(targets) -> bool:
    """Last check before sending: *targets* is the (jid, name) list the batch
    is about to go to. Counts distinct JIDs, not rows."""
    return len({jid for jid, _name in targets}) <= FORWARD_MAX_TARGETS
