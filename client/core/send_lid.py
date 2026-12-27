"""The @lid a message is sent to is the one WhatsApp holds for the number *now*.

A person who registered their number again has two @lids, and WhatsApp Web
keeps both: asking it for the number of the old one still answers. So the
cache, which learns pairs from history, list snapshots, @lid lookups and the
echoes of our own messages, can point a number back at the old account. A
message sent there opens a second conversation ("this chat belongs to an old
account") and stays at one tick forever.

Only the other direction, number -> @lid, says which account is current, so a
send asks it once per cached pair before trusting it.

A conversation can still be filed under the old @lid after that: the number it
belonged to is then asked for (and remembered), so the next send from it goes
to the current one too.
"""
import logging
from collections import OrderedDict

from core.api_client import api_get
from core.jid_device import strip_device_suffix
from core.ui_latency import on_main_thread

MAX_REMEMBERED = 1000
_TIMEOUT = 5


def _jid_in(body, *keys) -> str:
    """The first of *keys* in a /contact/pn-lid answer that holds a JID."""
    if not isinstance(body, dict):
        return ""
    if isinstance(body.get("response"), dict):
        body = body["response"]
    for key in keys:
        value = body.get(key)
        if isinstance(value, dict):
            value = value.get("_serialized") or value.get("id")
        if isinstance(value, str) and value:
            return strip_device_suffix(value)
    return ""


def lid_from_pn_lid(body) -> str:
    """The @lid in a /contact/pn-lid answer, or ''."""
    lid = _jid_in(body, "lid", "lidJid")
    return lid if lid.endswith("@lid") else ""


def phone_from_pn_lid(body) -> str:
    """The number in a /contact/pn-lid answer, as @s.whatsapp.net, or ''."""
    number = _jid_in(body, "phoneNumber", "pnJid")
    if number.endswith("@c.us"):
        number = number[:-len("@c.us")] + "@s.whatsapp.net"
    return number if number.endswith("@s.whatsapp.net") else ""


def _ask_pn_lid(owner, jid: str):
    """The /contact/pn-lid answer for *jid*, or None."""
    try:
        response = api_get(
            f"{owner.wpp_server}:{owner.wpp_port}/api/{owner.token}/contact/pn-lid/{jid}",
            headers={"Authorization": f"Bearer {owner.token}"},
            timeout=_TIMEOUT,
        )
        if response.status_code not in (200, 201):
            logging.info("[send_lid] pn-lid answered %s", response.status_code)
            return None
        return response.json()
    except Exception as exc:
        logging.warning("[send_lid] could not confirm the @lid: %s", type(exc).__name__)
        return None


def _remember(owner, name: str, key: str, value: str) -> None:
    store = owner.__dict__.setdefault(name, OrderedDict())
    store[key] = value
    while len(store) > MAX_REMEMBERED:
        store.popitem(last=False)


def confirmed_send_jid(owner, destination: str) -> str:
    """*destination*, moved to the number's current @lid when it is stale.

    Anything that is not a @lid is returned as it is, and so is everything when
    WhatsApp cannot be asked: the send then behaves as it did before. Never
    asks on the window's thread.
    """
    if not destination or not destination.endswith("@lid") or on_main_thread():
        return destination
    phone = (getattr(owner, "_lid_to_phone", {}).get(destination)
             or getattr(owner, "_send_lid_numbers", {}).get(destination))
    if not phone:
        phone = phone_from_pn_lid(_ask_pn_lid(owner, destination))
        if not phone:
            return destination
        _remember(owner, "_send_lid_numbers", destination, phone)
    confirmed = getattr(owner, "_confirmed_send_lids", {}).get(phone)
    cached = getattr(owner, "_phone_to_lid", {}).get(phone)
    if confirmed and confirmed == cached:
        return confirmed
    current = lid_from_pn_lid(_ask_pn_lid(owner, phone.replace("@s.whatsapp.net", "@c.us")))
    if not current:
        return destination
    if current != cached or owner._lid_to_phone.get(current) != phone:
        owner.register_jid_mapping(current, phone)
        if owner._lid_to_phone.get(current) != phone:
            # Refused by the self-mapping guard.
            return destination
    if current != destination:
        # Kept: the pair just registered took the old one out of the cache.
        _remember(owner, "_send_lid_numbers", destination, phone)
        logging.info("[send_lid] the @lid was stale; sending to the current one")
    _remember(owner, "_confirmed_send_lids", phone, current)
    return current
