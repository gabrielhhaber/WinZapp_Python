"""The two requests of core/contact_safety.py. Both block, so they run on a
worker thread, and neither ever raises."""
import logging

from core.api_client import api_get, api_post

#: The engine may ask WhatsApp for the keys of a device it never talked to.
TIMEOUT = 25


def _address(owner, jid: str) -> str:
    return getattr(owner, "_lid_to_phone", {}).get(jid) or jid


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
        return {}, "no_keys" if answer.status_code == 409 else "failed"
    except Exception as error:
        logging.warning("[contact_safety] security code failed: %s", type(error).__name__)
        return {}, "failed"


def report_contact(owner, jid: str) -> bool:
    """Whether WhatsApp took the report. Never repeated: after a timeout it may
    have been taken all the same."""
    try:
        answer = api_post(
            f"{owner.wpp_server}:{owner.wpp_port}/api/{owner.token}/report-contact",
            json={"contactId": _address(owner, jid)},
            headers={"Authorization": f"Bearer {owner.token}"}, timeout=TIMEOUT)
        if answer.status_code == 200:
            return True
        logging.warning("[contact_safety] report: HTTP %s", answer.status_code)
    except Exception as error:
        logging.warning("[contact_safety] report failed: %s", type(error).__name__)
    return False
