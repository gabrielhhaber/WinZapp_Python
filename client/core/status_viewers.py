"""Who viewed one of the account's own posted statuses, on WPPConnect.

The route is WinZapp's own (client/api_patches/src/controller/statusViewersController.ts).
Mirrors core/status_delete.py's shape: returns on success, ValueError with
the server's code otherwise ("unavailable" when there was none). The Neonize
engine answers the same GET .../status/:id/viewers shape of its own
(neonize_bridge/status_viewers.py) — status_tab/status_viewers.py picks
either call by the active engine.
"""

from core.api_client import account_endpoint, api_get
from core.status_delete import plain_key_id


def get_status_viewers(connection, status_id) -> list:
    """[{"jid": ..., "t": ...}] of who viewed `status_id` (one of the
    account's own posted statuses) and when. Raises ValueError with the
    server's code on failure ("unavailable" when there was none)."""
    status_id = plain_key_id(status_id)
    url, headers = account_endpoint(connection, f"status/{status_id}/viewers")
    try:
        response = api_get(url, headers=headers, timeout=30)
        body = response.json()
    except Exception:
        raise ValueError("unavailable") from None
    if response.status_code == 200 and isinstance(body, dict) and body.get("status") == "success":
        viewers = body.get("response")
        if not isinstance(viewers, list):
            # An empty list is read out as "nobody saw it", which this does not say.
            raise ValueError("unavailable")
        return viewers
    code = body.get("code") if isinstance(body, dict) else None
    raise ValueError(code if isinstance(code, str) and code else "unavailable")
