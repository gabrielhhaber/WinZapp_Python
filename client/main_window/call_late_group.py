"""A ringing call that turns out to be a group's call (issue 1378).

WhatsApp can invite to a group call without naming the group: the call rings
under the caller's name, and the Neonize bridge learns the group a moment later
from the call's lobby (calls.resolve_multiparty_group). It then sends the offer
again, and the ring already on screen takes the group's name.
"""
import logging

from core.call_logic import incoming_call_announcement


def name_ringing_call_group(window, identity: str, group_jid: str) -> bool:
    """Turns the ringing call ``identity`` into ``group_jid``'s call: its
    details, popup and bar, and one announcement with the group's name. False,
    with nothing changed, when the event names no group, when the call is not
    ringing here or when it already is a group's."""
    if not str(group_jid or "").endswith("@g.us"):
        return False
    details = getattr(window, "_incoming_call_details", {}).get(identity)
    if not details or details.get("is_group"):
        return False
    name = window._group_display_name(group_jid)
    message = incoming_call_announcement(window.i18n, name, is_group=True, is_video=False)
    details.update(group_jid=group_jid, is_group=True, name=name, message=message)
    dialog = getattr(window, "_incoming_call_dialogs", {}).get(identity)
    if dialog is not None:
        dialog.refresh_labels(message=message)
    window._sync_incoming_call_bar()
    # Not interrupting: the user may be in the middle of the popup's buttons.
    window.output(message, interrupt=False)
    logging.info("[incoming_call] group named after the ring began id=%s", identity)
    return True
