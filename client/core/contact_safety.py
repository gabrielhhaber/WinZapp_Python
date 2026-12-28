"""The rules of the contact information window's two actions about trust:
comparing the security code and reporting the contact to WhatsApp.

Both engines answer the same two routes (contactSafetyController.ts,
neonize_bridge/security_code.py and report_contact.py). No wx and no network
here: the requests are main_window/contact_safety.py and the controls
ui/dialogs/contact_safety.py.
"""

from core.chat_notices import is_one_to_one
from core.meta_ai import is_meta_ai_jid

CODE_DIGITS = 60
GROUP, PER_LINE = 5, 4


def applies_to(jid, is_self=False) -> bool:
    """Another person or a business: not a group or channel, not the user's
    own chat, not one of WhatsApp's bots (they have no security code)."""
    return is_one_to_one(jid) and not is_self and not is_meta_ai_jid(jid)


def code_lines(code) -> list:
    """The 60 digits as WhatsApp shows them, three lines of four groups of
    five, or [] for anything else: a wrong code is worse than none."""
    if not isinstance(code, str) or len(code) != CODE_DIGITS or not (code.isascii() and code.isdigit()):
        return []
    groups = [code[i:i + GROUP] for i in range(0, CODE_DIGITS, GROUP)]
    return [" ".join(groups[i:i + PER_LINE]) for i in range(0, len(groups), PER_LINE)]


def codes_of(answer) -> list:
    """The codes of a route's `response`, the one WhatsApp shows now first,
    each as its lines. Empty when there is none to show."""
    if not isinstance(answer, dict):
        return []
    return [lines for lines in (code_lines(answer.get("code")), code_lines(answer.get("alternate"))) if lines]


def security_code_text(codes, name, i18n) -> str:
    """What the window reads out: how to compare, then the digits."""
    parts = [i18n.t("security_code_explanation").format(name=name), "\n".join(codes[0])]
    for lines in codes[1:]:
        parts += [i18n.t("security_code_alternate"), "\n".join(lines)]
    return "\n\n".join(parts)


def copied_text(codes) -> str:
    return "\n\n".join("\n".join(lines) for lines in codes)
