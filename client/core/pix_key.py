"""A Pix key sent in a chat, told apart from an order.

WhatsApp carries a Pix key the way it carries a seller's order follow-up: an
interactive "native flow" message (usually `payment_info`) whose only button
holds the data as JSON, with a reference, the status "payment_requested" and a
total of zero. Read as an order update it showed as "Order update, reference
ABC: payment requested, total R$ 0.00" for a key somebody just shared.

What tells the two apart is in that same JSON (the shape WinZapp itself sends,
`neonize_bridge/interactive_send.py` pix_params, from wa-js sendPixKeyMessage):

- a `payment_settings` entry of type `pix_static_code` holding the key, its
  type, and the name it is registered to;
- `order.order_type` `ORDER_WITHOUT_AMOUNT`, or a total of zero: a key asks for
  no amount. A charge that merely accepts Pix has a total and is an order.

The key is the user's data and is never logged.

Pure: no wx, no main window; commerce.py keeps what this finds and asks it for
the row and the details.
"""

from __future__ import annotations

PIX_SETTING = "pix_static_code"
ORDER_WITHOUT_AMOUNT = "ORDER_WITHOUT_AMOUNT"

#: WhatsApp's key types and the string saying each. CPF and CNPJ are names of
#: Brazilian documents and are not translated.
KEY_TYPE_LABELS = {"CPF": "CPF", "CNPJ": "CNPJ"}

#: A key is at most 77 characters (a random key is 36); the rest bounds what a
#: modified client could make a row or a window carry.
KEY_LIMIT = 140
NAME_LIMIT = 80
INSTRUCTIONS_LIMIT = 300


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _zero_total(data):
    """True when the message's total is zero, False when it is anything else
    (or unreadable: an unreadable amount is not a promise of none)."""
    total = data.get("total_amount")
    if not isinstance(total, dict):
        return False
    value = total.get("value")
    return type(value) in (int, float) and value == 0


def _instructions(data):
    for row in data.get("external_payment_configurations") or ():
        if isinstance(row, dict) and row.get("type") == "payment_instruction":
            return _text(row.get("payment_instruction"), INSTRUCTIONS_LIMIT)
    return ""


def pix_from_params(data):
    """The Pix key a message's button data carries, as
    {"key", "keyType", "name", "instructions"}, or None when the message is
    not a Pix key (an order, or a charge that accepts Pix among its methods)."""
    if not isinstance(data, dict):
        return None
    order = data.get("order") if isinstance(data.get("order"), dict) else {}
    if order.get("order_type") != ORDER_WITHOUT_AMOUNT and not _zero_total(data):
        return None
    settings = data.get("payment_settings")
    for setting in settings if isinstance(settings, list) else ():
        if not isinstance(setting, dict) or setting.get("type") != PIX_SETTING:
            continue
        pix = setting.get(PIX_SETTING)
        key = _text(pix.get("key"), KEY_LIMIT) if isinstance(pix, dict) else ""
        if not key:
            continue
        return {
            "key": key,
            "keyType": _text(pix.get("key_type"), 16).upper(),
            "name": _text(pix.get("merchant_name"), NAME_LIMIT),
            "instructions": _instructions(data),
        }
    return None


def zero_amount_shape(data):
    """What a zero-amount order update carries, with no value in it, for the
    log when such a message was not recognised as a Pix key: the order type and
    the kinds of payment setting. Enough to see what WhatsApp sent without
    writing a key, a name or a reference to a file."""
    if not isinstance(data, dict) or not _zero_total(data):
        return ""
    order = data.get("order") if isinstance(data.get("order"), dict) else {}
    settings = data.get("payment_settings")
    kinds = [str(row.get("type"))[:24] for row in settings if isinstance(row, dict)] \
        if isinstance(settings, list) else []
    return f"order_type={str(order.get('order_type'))[:32]} settings={kinds}"


def pix_of(msg):
    """The Pix key a stored order-update message holds, or None."""
    if not isinstance(msg, dict) or msg.get("messageType") != "orderUpdateMessage":
        return None
    data = (msg.get("message") or {}).get("orderUpdateMessage")
    pix = data.get("pix") if isinstance(data, dict) else None
    return pix if isinstance(pix, dict) and _text(pix.get("key"), KEY_LIMIT) else None


def is_pix_key_message(msg):
    return pix_of(msg) is not None


def pix_key_text(msg):
    """The key itself, for the clipboard; "" for a message that is not one."""
    pix = pix_of(msg)
    return _text(pix.get("key"), KEY_LIMIT) if pix else ""


def key_type_label(key_type, i18n):
    """\"phone\", \"CPF\"...; "" for a type WhatsApp may add later: never guessed."""
    if key_type in KEY_TYPE_LABELS:
        return KEY_TYPE_LABELS[key_type]
    if key_type == "PHONE":
        return i18n.t("commerce_pix_type_phone")
    if key_type == "EMAIL":
        return i18n.t("commerce_pix_type_email")
    if key_type == "EVP":
        return i18n.t("commerce_pix_type_random")
    return ""


def pix_label(msg, i18n):
    """\"Pix key received: phone, Maria Silva\" for a row. The key is not in
    the row: it is read out in the details, where it can be copied."""
    pix = pix_of(msg) or {}
    mine = (msg.get("key") or {}).get("fromMe") is True
    head = i18n.t("commerce_pix_sent") if mine else i18n.t("commerce_pix_received")
    parts = [part for part in (key_type_label(pix.get("keyType"), i18n), _text(pix.get("name"), NAME_LIMIT))
             if part]
    return f"{head}: {', '.join(parts)}" if parts else head


def pix_description(msg, i18n):
    """The details of a Pix key, one fact per line: what the row says, the key
    and the instructions the sender wrote."""
    pix = pix_of(msg) or {}
    lines = [pix_label(msg, i18n), i18n.t("commerce_pix_key_line").format(key=pix_key_text(msg))]
    instructions = _text(pix.get("instructions"), INSTRUCTIONS_LIMIT)
    if instructions:
        lines.append(i18n.t("commerce_pix_instructions").format(text=instructions))
    return "\n".join(lines)
