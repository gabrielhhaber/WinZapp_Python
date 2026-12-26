"""The security code of a one-to-one chat: the 60 digits the two people read to
each other to check that nobody sits between them.

GET /api/<session>/security-code/<contact> answers `response`:
{"code": 60 digits, "alternate": 60 digits or ""}. The same body as WinZapp's
route on WPPConnect (contactSafetyController.ts).

The computation is WhatsApp Web's (WAWebIdentityVerificationApi, read over CDP
on 2026-12-26; this module's result was compared with the page's for a real
contact and is the same). Each side's half is Signal's numeric fingerprint:
5200 rounds of SHA-512 over the public identity keys of ALL that person's
devices, sorted and joined, and an identifier of the person; the two halves
sorted and joined are the code. WhatsApp has two identifiers:

- "v4": the digits of the @lid. What an account whose number may be hidden
  uses, and WhatsApp Web's default today: `code`;
- "v3": the country calling code and the last four to six digits of the phone
  number: `alternate`, for a contact whose WhatsApp still shows that one.

The keys come from the store the messages are encrypted with (neonize's
`identity_keys`, neonize_patches/neonize/0042), never from a question to the
server alone: a server that lies about a key would answer the true one here
and the comparison would prove nothing. A device with a hosted key (a
business on Meta's cloud) is left out, as WhatsApp Web does.

The functions at the top are pure (test_security_code.py).
"""
import asyncio
import base64
import hashlib
import logging
import re

from aiohttp import web

import msgmap
import raw_queries as rq

log = logging.getLogger("bridge")

ROUNDS = 5200
#: The country calling code and the last digits WhatsApp keeps of a number.
_PHONE = re.compile(r"^([17]|2[07]|3[0123469]|4[013456789]|5[12345678]|6[0123456]"
                    r"|8[1246]|9[0123458]|\d{3})\d*?(\d{4,6})$")


def phone_identifier(number) -> str:
    match = _PHONE.match(str(number or ""))
    return match.group(1) + match.group(2) if match else ""


def key_list(keys) -> bytes:
    """The devices' keys sorted byte by byte and joined."""
    return b"".join(sorted(keys))


def half(keys: bytes, identifier: str) -> str:
    """The thirty digits of one person."""
    digest = b"\x00\x00" + keys + identifier.encode()
    for _ in range(ROUNDS):
        digest = hashlib.sha512(digest + keys).digest()
    return "".join(f"{int.from_bytes(digest[i:i + 5], 'big') % 100000:05d}"
                   for i in range(0, 30, 5))


def code(my_keys, my_identifier, their_keys, their_identifier) -> str:
    """The sixty digits, the same on both sides; "" when something is missing."""
    if not (my_keys and their_keys and my_identifier and their_identifier):
        return ""
    return "".join(sorted((half(key_list(my_keys), my_identifier),
                           half(key_list(their_keys), their_identifier))))


# ----------------------------------------------------------------- the bridge
class NoKeys(ValueError):
    """A device has no key yet: the two people have to exchange a message."""


def identity_keys(client, contact):
    """(my devices' keys, theirs), with the type byte WhatsApp Web's keys have
    and whatsmeow's do not. Raises NoKeys when a device has none, ValueError
    when the engine could not tell (a timeout, an unreadable store).
    Blocks: it can ask the server for a new device's keys."""
    answer = client.security_code_keys(contact)
    if "error" in answer:
        # ErrNoIdentityKey in whatsmeow's identitykeys.go
        missing = "no identity key for a device" in str(answer["error"])
        raise NoKeys("keys") if missing else ValueError("engine")
    sides = [[b"\x05" + base64.b64decode(k) for k in answer.get(side) or ()]
             for side in ("mine", "theirs")]
    if not all(sides) or any(len(k) != 33 for side in sides for k in side):
        raise ValueError("keys")
    return sides


def available(client) -> bool:
    """Whether this neonize build can read the keys (0042)."""
    return rq.build_has(client, "security_code_keys", "SecurityCodeKeys")


def _user(jid) -> str:
    return str(jid or "").partition("@")[0].partition(":")[0].partition(".")[0]


def read_code(s, contact) -> dict:
    """The route's `response`. Runs on a thread."""
    other = s._other_address(contact)
    addresses = {a.partition("@")[2]: _user(a) for a in (contact, other) if a}
    me = {a.partition("@")[2]: _user(a) for a in (s.me, s.lid) if a}
    mine, theirs = identity_keys(s.client, contact)
    by_lid = code(mine, me.get("lid"), theirs, addresses.get("lid"))
    by_phone = code(mine, phone_identifier(me.get("s.whatsapp.net")),
                    theirs, phone_identifier(addresses.get("s.whatsapp.net")))
    if not by_lid and not by_phone:
        raise ValueError("identifiers")
    return {"code": by_lid or by_phone, "alternate": by_phone if by_lid else ""}


def register_routes(r, *, session, ok):
    async def security_code(req):
        s = session(req)
        contact = msgmap.jid_whatsmeow(req.match_info["jid"].replace("~", ""))
        if contact.partition("@")[2] not in ("s.whatsapp.net", "lid"):
            return web.json_response({"status": "error", "code": "invalid_contact"}, status=400)
        if s.status != "CONNECTED" or not available(s.client):
            return web.json_response({"status": "error", "code": "unavailable"}, status=503)
        try:
            answer = await asyncio.get_running_loop().run_in_executor(None, read_code, s, contact)
        except Exception as error:
            log.warning("security-code failed (%s)", type(error).__name__)
            if isinstance(error, NoKeys):
                return web.json_response({"status": "error", "code": "no_keys"}, status=409)
            return web.json_response({"status": "error", "code": "failed"}, status=500)
        return ok(status="success", response=answer)

    r.add_get("/api/{tok}/security-code/{jid}", security_code)
