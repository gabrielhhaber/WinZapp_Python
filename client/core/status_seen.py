"""Tell WhatsApp that a contact's status was seen, so the phone stops showing
it as unread and the poster's viewers list lists this account.

Both engines answer POST .../status/:id/seen (WPPConnect:
client/api_patches/src/controller/statusSeenController.ts; Neonize:
neonize_bridge/server.py, which knows the poster from its own store).
Best effort and never retried: the local "viewed" mark does not wait for it.
"""

from core.api_client import api_post
from core.status_delete import plain_key_id


def mark_status_seen(connection, status_id, author) -> bool:
    """POST the seen receipt of *status_id*, posted by *author* (a jid).
    True when the server confirmed it."""
    status_id = plain_key_id(status_id)
    if not status_id:
        return False
    server, port, token = connection
    url = f"{server}:{port}/api/{token}/status/{status_id}/seen"
    try:
        response = api_post(url, json={"author": author or ""},
                            headers={"Authorization": f"Bearer {token}"}, timeout=30)
        body = response.json()
    except Exception:
        return False
    return (response.status_code == 200 and isinstance(body, dict)
            and body.get("status") == "success")
