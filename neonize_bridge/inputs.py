"""Reading and validating what arrives on the local port: the JSON body, the
session name and the body file. Tested in test_inputs.py.
"""
import re

from chat_sending import base64_data

_SESSION_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}")


def valid_session_name(name) -> bool:
    """The name becomes a folder in data: no separators, no '..'."""
    return bool(_SESSION_NAME.fullmatch(str(name or "")))


async def body_of(req) -> dict:
    """The request's JSON object, {} whatever kept it from being read."""
    try:
        body = await req.json()
    except Exception:
        body = {}
    return body if isinstance(body, dict) else {}


async def json_object(req) -> dict:
    """The request's JSON object, {} when it is not one. Unlike body_of(), only
    text that is not JSON counts as empty: a body over the server's limit still
    answers 413 (aiohttp's HTTPRequestEntityTooLarge is not a ValueError)."""
    try:
        body = await req.json()
    except ValueError:
        body = {}
    return body if isinstance(body, dict) else {}


def body_bytes(body) -> bytes:
    """Bytes of the `path` field (base64 data URI or plain base64). Never opens
    a file on disk: the path comes from whoever talks to the local port."""
    return base64_data((body or {}).get("path"))[0]


def whole_text(text):
    """`text` with each pair of loose UTF-16 halves joined into its character
    and each half without its pair removed. An emoji the client split into two
    surrogates (one per wx char event) cannot be encoded into the message's
    protobuf: send-mentioned answered 500 with "surrogates not allowed" and the
    message never left. Anything that is not a str comes back unchanged."""
    if not isinstance(text, str) or not any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "ignore")
