"""The @lid a message is sent to is the one WhatsApp holds for the number *now*.

A person who registered their number again has two @lids, and WhatsApp Web
keeps both: asking it for the number of the old one still answers. So the
cache, which learns pairs from history, list snapshots, @lid lookups and the
echoes of our own messages, can point a number back at the old account. A
message sent there opens a second conversation ("this chat belongs to an old
account") and stays at one tick forever.

Only the other direction, number -> @lid, says which account is current, so a
send asks it once per cached pair before trusting it.
"""
import logging
from collections import OrderedDict

from core.api_client import api_get
from core.jid_device import strip_device_suffix
from core.ui_latency import on_main_thread

MAX_CONFIRMED = 1000
_TIMEOUT = 5


def lid_from_pn_lid(body) -> str:
    """The @lid in a /contact/pn-lid answer, or ''."""
    if not isinstance(body, dict):
        return ""
    if isinstance(body.get("response"), dict):
        body = body["response"]
    lid = body.get("lid") or body.get("lidJid")
    if isinstance(lid, dict):
        lid = lid.get("_serialized") or lid.get("id")
    if not isinstance(lid, str):
        return ""
    lid = strip_device_suffix(lid)
    return lid if lid.endswith("@lid") else ""


def _ask_current_lid(owner, phone: str) -> str:
    try:
        number = phone.replace("@s.whatsapp.net", "@c.us")
        response = api_get(
            f"{owner.wpp_server}:{owner.wpp_port}/api/{owner.token}/contact/pn-lid/{number}",
            headers={"Authorization": f"Bearer {owner.token}"},
            timeout=_TIMEOUT,
        )
        if response.status_code not in (200, 201):
            logging.info("[send_lid] pn-lid answered %s", response.status_code)
            return ""
        return lid_from_pn_lid(response.json())
    except Exception as exc:
        logging.warning("[send_lid] could not confirm the @lid: %s", type(exc).__name__)
        return ""


def confirmed_send_jid(owner, destination: str) -> str:
    """*destination*, moved to the number's current @lid when the cache is stale.

    Anything that is not a @lid of a known number is returned as it is, and so
    is everything when WhatsApp cannot be asked: the send then behaves as it
    did before. Never asks on the window's thread.
    """
    if not destination or not destination.endswith("@lid"):
        return destination
    phone = getattr(owner, "_lid_to_phone", {}).get(destination, "")
    if not phone or on_main_thread():
        return destination
    confirmed = owner.__dict__.setdefault("_confirmed_send_lids", OrderedDict())
    if confirmed.get(phone) == destination:
        return destination
    current = _ask_current_lid(owner, phone)
    if not current:
        return destination
    if owner._lid_to_phone.get(current) != phone or owner._phone_to_lid.get(phone) != current:
        owner.register_jid_mapping(current, phone)
        if owner._lid_to_phone.get(current) != phone:
            # Refused by the self-mapping guard.
            return destination
        logging.info("[send_lid] the cached @lid was stale; sending to the current one")
    confirmed[phone] = current
    while len(confirmed) > MAX_CONFIRMED:
        confirmed.popitem(last=False)
    return current
