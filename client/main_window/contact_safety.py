"""The two requests of core/contact_safety.py. Both block, so they run on a
worker thread, and neither ever raises."""
import logging

from core.api_client import api_get, api_post
from core.send_refusal import never_connected

#: What came of a report.
REPORTED, NOT_REPORTED, UNCONFIRMED = "reported", "not_reported", "unconfirmed"

#: The engine may ask WhatsApp for the keys of a device it never talked to.
TIMEOUT = 25


def _address(owner, jid: str) -> str:
    return getattr(owner, "_lid_to_phone", {}).get(jid) or jid


def _code(answer) -> str:
    try:
        body = answer.json()
    except (ValueError, TypeError):
        return ""
    return str(body.get("code") or "") if isinstance(body, dict) else ""


def fetch_security_code(owner, jid: str):
    """(`response`, "") or ({}, reason): "no_keys" when the two people have to
    exchange a message first, "failed" for everything else."""
    try:
        answer = api_get(
            f"{owner.wpp_server}:{owner.wpp_port}/api/{owner.token}/security-code/{_address(owner, jid)}",
            headers={"Authorization": f"Bearer {owner.token}"}, timeout=TIMEOUT)
        if answer.status_code == 200:
            response = (answer.json() or {}).get("response")
            return (response, "") if isinstance(response, dict) else ({}, "failed")
        logging.info("[contact_safety] security code: HTTP %s", answer.status_code)
        return {}, "no_keys" if answer.status_code == 409 and _code(answer) == "no_keys" else "failed"
    except Exception as error:
        logging.warning("[contact_safety] security code failed: %s", type(error).__name__)
        return {}, "failed"


def report_contact(owner, jid: str) -> str:
    """REPORTED, NOT_REPORTED (certainly not) or UNCONFIRMED: after a timeout, or
    when the engine lost the answer, WhatsApp may have taken it. Never repeated
    here, and the user is told which of the last two it was."""
    try:
        answer = api_post(
            f"{owner.wpp_server}:{owner.wpp_port}/api/{owner.token}/report-contact",
            json={"contactId": _address(owner, jid)},
            headers={"Authorization": f"Bearer {owner.token}"}, timeout=TIMEOUT)
        if answer.status_code == 200:
            return REPORTED
        logging.warning("[contact_safety] report: HTTP %s", answer.status_code)
        # 502 is WhatsApp's refusal and 503 an engine that is not ready.
        return NOT_REPORTED if answer.status_code < 500 or answer.status_code in (502, 503) else UNCONFIRMED
    except Exception as error:
        logging.warning("[contact_safety] report failed: %s", type(error).__name__)
        return NOT_REPORTED if never_connected(error) else UNCONFIRMED
