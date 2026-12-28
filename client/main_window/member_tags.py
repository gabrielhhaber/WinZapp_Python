"""The two requests of core/member_tags.py. Both block, so they run on a worker
thread, and neither ever raises."""
import logging

from core.api_client import account_endpoint, api_get, api_post
from core.send_refusal import never_connected

#: The answer comes from what the engine keeps, without asking WhatsApp. The
#: list of participants waits for it, so it does not wait long.
READ_TIMEOUT = 3
#: Longer than the engine's own limits, whose answer says what happened.
CHANGE_TIMEOUT = 40


def _endpoint(owner, path):
    return account_endpoint((owner.wpp_server, owner.wpp_port, owner.token), path)


def fetch_member_tags(owner, group: str) -> "dict | None":
    """The `response` of `/member-tags/<group>`; None when it is not known (an
    engine without the route, or a failure)."""
    try:
        url, headers = _endpoint(owner, f"member-tags/{group}")
        answer = api_get(url, headers=headers, timeout=READ_TIMEOUT)
        if answer.status_code != 200:
            logging.info("[member_tags] not available: HTTP %s", answer.status_code)
            return None
        response = (answer.json() or {}).get("response")
        return response if isinstance(response, dict) else None
    except Exception as error:
        logging.warning("[member_tags] read failed: %s", type(error).__name__)
        return None


def change_member_tag(owner, group: str, tag: str) -> str:
    """Changes this account's own tag ("" removes it). "" when it was done, or
    why not: the engine's code, "failed" or "unconfirmed" (it may have been
    changed all the same). Never repeated here."""
    try:
        url, headers = _endpoint(owner, f"member-tags/{group}/mine")
        answer = api_post(url, json={"tag": tag}, headers=headers, timeout=CHANGE_TIMEOUT)
        if answer.status_code == 200:
            return ""
        logging.info("[member_tags] change: HTTP %s", answer.status_code)
        try:
            code = (answer.json() or {}).get("code")
        except (ValueError, AttributeError):
            code = None
        return str(code or "failed")
    except Exception as error:
        logging.warning("[member_tags] change failed: %s", type(error).__name__)
        return "failed" if never_connected(error) else "unconfirmed"
