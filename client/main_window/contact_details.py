"""The request behind the contact information window's extra lines (#258).

Runs on the window's background worker, before its text is filled in: the
text takes the focus and is read out once, so a line added later would never
be heard. The wait is short for the same reason, and a failure (or a server
without the route) only leaves the lines out.
"""
import logging

from core.api_client import api_get

TIMEOUT = 6
#: A group has one line to gain from it (the advanced privacy).
GROUP_TIMEOUT = 3


def fetch_contact_details(owner, jid: str) -> dict:
    """The `response` of `/contact-details/<jid>`, or {}. Never raises."""
    jid = getattr(owner, "_lid_to_phone", {}).get(jid) or jid
    if not jid.endswith(("@s.whatsapp.net", "@c.us", "@lid", "@g.us")):
        return {}
    try:
        answer = api_get(
            f"{owner.wpp_server}:{owner.wpp_port}/api/{owner.token}/contact-details/{jid}",
            headers={"Authorization": f"Bearer {owner.token}"},
            timeout=GROUP_TIMEOUT if jid.endswith("@g.us") else TIMEOUT)
        if answer.status_code != 200:
            logging.info("[contact_details] not available: HTTP %s", answer.status_code)
            return {}
        details = (answer.json() or {}).get("response")
        return details if isinstance(details, dict) else {}
    except Exception as error:
        logging.warning("[contact_details] request failed: %s", type(error).__name__)
        return {}
