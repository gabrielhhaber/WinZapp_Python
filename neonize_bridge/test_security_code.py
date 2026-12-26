"""The security code of a chat (security_code.py)."""
import asyncio
import base64
import hashlib
from types import SimpleNamespace as N

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import security_code as sc

A, B, C = (bytes([n]) * 32 for n in (1, 2, 3))


def typed(key):
    return b"\x05" + key


def test_both_people_see_the_same_code_whatever_the_order_of_the_devices():
    mine, theirs = [typed(A), typed(B)], [typed(C)]
    seen = sc.code(mine, "111", theirs, "222")
    assert len(seen) == 60 and seen.isdigit()
    assert sc.code(theirs, "222", mine[::-1], "111") == seen


def test_another_key_or_another_person_changes_it():
    seen = sc.code([typed(A)], "111", [typed(B)], "222")
    assert sc.code([typed(A)], "111", [typed(C)], "222") != seen
    assert sc.code([typed(A)], "111", [typed(B)], "223") != seen
    assert sc.code([typed(A)], "111", [typed(B), typed(C)], "222") != seen


def test_the_half_is_signal_s_numeric_fingerprint():
    keys = typed(A)
    digest = b"\x00\x00" + keys + b"111"
    for _ in range(5200):
        digest = hashlib.sha512(digest + keys).digest()
    assert sc.half(keys, "111")[:5] == f"{int.from_bytes(digest[:5], 'big') % 100000:05d}"


def test_nothing_is_shown_with_a_part_missing():
    assert sc.code([], "1", [typed(A)], "2") == ""
    assert sc.code([typed(A)], "", [typed(A)], "2") == ""


@pytest.mark.parametrize("number, expected", [
    ("5511900000001", "55000001"), ("12025550100", "1550100"), ("351910000002", "351000002"), ("", "")])
def test_the_identifier_of_a_number(number, expected):
    assert sc.phone_identifier(number) == expected


class Client:
    def __init__(self, answer):
        self.answer = answer

    def security_code_keys(self, _contact):
        return self.answer


def session(answer, other="5511900000001@s.whatsapp.net"):
    return N(client=Client(answer), status="CONNECTED", me="5511900000009@s.whatsapp.net", lid="999@lid",
             _other_address=lambda jid: other)


def encoded(*keys):
    return [base64.b64encode(k).decode() for k in keys]


KEYS = {"mine": encoded(A, B), "theirs": encoded(C)}


def test_the_lid_code_comes_first_and_the_number_s_beside_it():
    answer = sc.read_code(session(KEYS), "777@lid")
    mine, theirs = [typed(A), typed(B)], [typed(C)]
    assert answer == {"code": sc.code(mine, "999", theirs, "777"),
                      "alternate": sc.code(mine, "55000009", theirs, "55000001")}
    assert sc.read_code(session(KEYS, other=""), "777@lid")["alternate"] == ""
    only_number = sc.read_code(session(KEYS, other=""), "5511900000001@s.whatsapp.net")
    assert only_number == {"code": answer["alternate"], "alternate": ""}


@pytest.mark.parametrize("answer", [
    {"error": "no identity key for a device"}, {"mine": encoded(A), "theirs": []}, {},
    {"mine": encoded(A), "theirs": encoded(b"short")}])
def test_a_missing_key_is_never_a_wrong_code(answer):
    with pytest.raises(ValueError):
        sc.read_code(session(answer), "777@lid")


def test_the_route(monkeypatch):
    monkeypatch.setattr(sc, "available", lambda client: client is not None)
    s = session(KEYS)

    async def run():
        app = web.Application()
        sc.register_routes(app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            async def get(jid):
                answer = await http.get(f"/api/t/security-code/{jid}")
                return answer.status, await answer.json()
            status, body = await get("777@lid")
            assert status == 200 and len(body["response"]["code"]) == 60
            assert (await get("1-2@g.us"))[0] == 400
            s.client.answer = {"error": "context deadline exceeded"}
            assert await get("777@lid") == (500, {"status": "error", "code": "failed"})
            s.client.answer = {"error": "no identity key for a device"}
            assert await get("777@lid") == (409, {"status": "error", "code": "no_keys"})
            s.client = None
            assert (await get("777@lid"))[0] == 503
    asyncio.run(run())


def test_a_build_without_the_keys_is_not_available():
    assert sc.available(None) is False and sc.available(N()) is False
