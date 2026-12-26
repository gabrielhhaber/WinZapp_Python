"""The contact information window's extra fields on the Neonize engine."""
import asyncio
import base64
from types import SimpleNamespace as N

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import contact_details as cd
import raw_queries as rq

PHONE = "5511900000001@s.whatsapp.net"


def n(tag, text=None, attrs=None, children=None):
    content = children if text is None else {"bytes": base64.b64encode(text.encode()).decode()}
    return rq.node(tag, attrs, content)


def person(*fields):
    return n("iq", children=[n("usync", children=[n("result"), n("list", children=[
        n("user", attrs={"jid": PHONE}, children=list(fields))])])])


def name(**attrs):
    return n("business", children=[n("verified_name", attrs=attrs)])


def test_the_query_asks_for_the_badge_the_devices_and_the_username():
    query = cd.details_query("9@lid", sid="s")
    (usync,) = query["content"]
    asked, users = usync["content"]
    assert usync["attrs"]["mode"] == "query"
    assert [c["tag"] for c in asked["content"]] == ["business", "devices", "username"]
    assert users["content"] == [{"tag": "user", "attrs": {"jid": {"jid": "9@lid"}}}]


def test_an_ordinary_person():
    assert cd.parse_person(person(n("username", "some.one"))) == {
        "username": "some.one", "verified": False, "managedBy": None, "isBusiness": False}
    refused = n("username", children=[n("error", attrs={"code": "404"})])
    assert cd.parse_person(person(refused))["username"] == ""
    assert cd.parse_person({"tag": "iq"})["isBusiness"] is False


@pytest.mark.parametrize("attrs, hosted, expected", [
    ({}, False, None), ({"actual_actors": "1", "host_storage": "1"}, False, None),
    ({"actual_actors": "2", "host_storage": "1"}, False, "partner"),
    ({"actual_actors": "2", "host_storage": "2"}, False, "meta"),
    ({"actual_actors": "1", "host_storage": "2"}, False, "meta"),
    ({"actual_actors": "3", "host_storage": "2"}, False, None), ({}, True, "meta")])
def test_who_manages_the_chat(attrs, hosted, expected):
    devices = n("devices", children=[n("device-list", children=[
        n("device", attrs={"id": "0"}), n("device", attrs={"id": "99", "is_hosted": str(hosted).lower()})])])
    found = cd.parse_person(person(name(verified_level="high", **attrs), devices))
    assert (found["managedBy"], found["verified"], found["isBusiness"]) == (expected, True, True)


PROFILE = n("iq", children=[n("business_profile", children=[n("profile", attrs={"jid": PHONE}, children=[
    n("description", "Bread"), n("address", "Street 1"), n("email", "a@b.c"), n("website", "https://a.b"),
    n("member_since_text", "Joined in March, 2019"),
    n("categories", children=[n("category", "Bakery", {"id": "1"})]),
    n("business_hours", attrs={"timezone": "America/Sao_Paulo"}, children=[
        n("business_hours_config", attrs={"day_of_week": "mon", "mode": "specific_hours",
                                          "open_time": "480", "close_time": "720"}),
        n("business_hours_config", attrs={"day_of_week": "mon", "mode": "specific_hours",
                                          "open_time": "780", "close_time": "1080"}),
        n("business_hours_config", attrs={"day_of_week": "tue", "mode": "open_24h"})])])])])


class Client:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def send_iq(self, query):
        self.asked.append(query["namespace"])
        answer = self.answers.pop(0)
        return answer if "error" in answer else {"node": answer}

    def send_mex(self, *_args):
        raise AssertionError("not used")


def test_a_business_is_asked_for_its_profile_and_a_person_is_not():
    client = Client(person(name(verified_level="low")), PROFILE)
    details, whole = cd.read_details(client, PHONE)
    assert whole is True
    assert client.asked == ["usync", "w:biz"]
    assert details["business"] == {
        "categories": ["Bakery"], "description": "Bread", "address": "Street 1", "email": "a@b.c",
        "websites": ["https://a.b"], "memberSince": "Joined in March, 2019", "hours": [
            {"day": "mon", "mode": "specific_hours", "ranges": [[480, 720], [780, 1080]]},
            {"day": "tue", "mode": "open_24h", "ranges": []}]}
    client = Client(person(n("username", "x")))
    assert cd.read_details(client, PHONE) == ({
        "username": "x", "verified": False, "managedBy": None, "advancedPrivacy": None, "business": None}, True)


def test_a_refused_profile_keeps_the_rest():
    details, whole = cd.read_details(Client(person(name(verified_level="high")), {"error": "x"}), PHONE)
    assert whole is False       # asked again next time, not in ten minutes
    assert details["verified"] is True and details["business"] is None


def test_the_route_keeps_its_answer_and_forgets_the_oldest(monkeypatch):
    asked = []
    monkeypatch.setattr(cd, "read_details", lambda client, jid: (
        asked.append(jid) or {"n": len(asked)}, jid[0] != "7"))
    monkeypatch.setattr(cd, "MAX_ENTRIES", 2)
    monkeypatch.setattr(cd.rq, "available", lambda client: client != "old")
    s = N(name="s", client="new", status="CONNECTED", chat_privacy=lambda jid: jid[0] == "2")

    async def run():
        app = web.Application()
        cd.register_routes(app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            async def get(jid):
                answer = await http.get(f"/api/t/contact-details/{jid}")
                return answer.status, await answer.json()
            assert await get("1@c.us") == (
                200, {"status": "success", "response": {
                    "n": 1, "advancedPrivacy": False, "advancedPrivacySource": "messages"}})
            assert (await get("1@c.us"))[1]["response"]["n"] == 1
            assert (await get("2@c.us"))[1]["response"]["advancedPrivacy"] is True
            await get("3@c.us"); await get("1@c.us")
            assert asked == ["1@s.whatsapp.net", "2@s.whatsapp.net", "3@s.whatsapp.net", "1@s.whatsapp.net"]
            for n in (5, 6):        # an answer with a part missing is not kept
                assert (await get("7@c.us"))[1]["response"]["n"] == n
            assert (await get("1@newsletter"))[0] == 400
            s.client = "old"
            assert (await get("9@c.us"))[0] == 503 and (await get("1@c.us"))[0] == 200
    asyncio.run(run())


def test_a_group_answers_its_advanced_privacy_every_time(monkeypatch):
    """Not kept: an admin can change it at any moment."""
    on = n("iq", children=[n("group", children=[n("limit_sharing_enabled", attrs={"trigger": "1"})])])
    client = Client(on, n("iq", children=[n("group", children=[])]))
    monkeypatch.setattr(cd.rq, "available", lambda client: True)
    s = N(name="s", client=client, status="CONNECTED")

    async def run():
        app = web.Application()
        cd.register_routes(app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            told = []
            for _ in range(2):
                answer = await http.get("/api/t/contact-details/1-2@g.us")
                told.append((await answer.json())["response"])
            assert [d["advancedPrivacy"] for d in told] == [True, False]
            assert set(told[0]) == set(cd.group_details(Client(on), "1-2@g.us")[0])
    asyncio.run(run())
    assert client.asked == ["w:g2", "w:g2"]
