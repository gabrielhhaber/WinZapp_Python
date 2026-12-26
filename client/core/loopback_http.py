"""HTTP sessions whose calls to this computer never go through a proxy.

requests follows the proxy of the environment and of Windows, and Windows only
exempts 127.0.0.1 when the user's exception list says so. With a proxy or a VPN
client installed, every call to WinZapp's own server (reads, sends) was handed
to it: what it dropped, cut or timed out looked like a send nobody confirmed, on
both engines alike (issue 1091). Every other address keeps following the proxy.

The event stream connects by websocket-client, which has its own rules: it
ignores the session and Windows's proxy and follows `http_proxy` of the
environment, so it is told apart (WEBSOCKET_DIRECT).
"""

import ipaddress
from urllib.parse import urlsplit

import requests

#: An empty proxy for a scheme wins over the environment's and Windows's.
_NO_PROXY = {"http": "", "https": ""}

#: Options for websocket-client. A list of its own replaces NO_PROXY's, which
#: is right here: the stream only ever goes to this computer.
WEBSOCKET_DIRECT = {"http_no_proxy": ["127.0.0.1", "localhost", "::1"]}


def is_loopback(url) -> bool:
    try:
        host = urlsplit(str(url)).hostname or ""
    except ValueError:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class LoopbackDirectSession(requests.Session):
    """A `requests.Session` that reaches this computer directly."""

    def merge_environment_settings(self, url, proxies, stream, verify, cert):
        if is_loopback(url):
            proxies = {**(proxies or {}), **_NO_PROXY}
        return super().merge_environment_settings(url, proxies, stream, verify, cert)
