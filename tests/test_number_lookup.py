"""core.number_lookup: the canonical phone JID of a typed number."""
from types import SimpleNamespace as N

from core import number_lookup


def body(serialized, exists=True):
    return {"response": {"numberExists": exists, "id": {"_serialized": serialized}}}


def test_typed_number_identity_gives_the_registered_form():
    assert number_lookup.typed_number_identity(body("555193050236@c.us")) == (
        "555193050236@s.whatsapp.net", "")


def test_typed_number_identity_is_empty_for_unknown_lid_or_garbage():
    empty = ("", "")
    assert number_lookup.typed_number_identity(body("5551@c.us", exists=False)) == empty
    assert number_lookup.typed_number_identity(body("abc@lid")) == empty
    assert number_lookup.typed_number_identity(None) == empty
    assert number_lookup.typed_number_identity({"response": []}) == empty


def test_resolve_typed_number_falls_back_to_empty_on_failure(monkeypatch):
    mw = N(wpp_server="http://127.0.0.1", wpp_port=6300, token="t")

    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(number_lookup, "api_get", boom)
    assert number_lookup.resolve_typed_number(mw, "5551993050236") == ""


def test_resolve_typed_number_uses_the_engine_answer(monkeypatch):
    mw = N(wpp_server="http://127.0.0.1", wpp_port=6300, token="t")
    seen = []

    def fake(url, **k):
        seen.append(url)
        return N(status_code=200, json=lambda: body("555193050236@c.us"))
    monkeypatch.setattr(number_lookup, "api_get", fake)
    assert number_lookup.resolve_typed_number(mw, "5551993050236") == "555193050236@s.whatsapp.net"
    assert seen[0].endswith("/api/t/check-number-status/5551993050236")


def test_a_lid_answer_gives_the_number_it_belongs_to():
    """WhatsApp Web answers a typed number with the @lid (2026-11-17); the
    number WinZapp's patch adds is WhatsApp's own form, without the 9th digit
    the user typed, so no second conversation is opened next to the real one."""
    answer = {"response": {"numberExists": True, "id": {"_serialized": "123456789012345@lid"},
                           "phoneNumber": "555193050236@c.us"}}
    assert number_lookup.typed_number_identity(answer) == (
        "555193050236@s.whatsapp.net", "123456789012345@lid")


def test_resolve_typed_number_bridges_the_answered_lid(monkeypatch):
    registered = []
    mw = N(wpp_server="http://127.0.0.1", wpp_port=6300, token="t",
           register_jid_mapping=lambda lid, phone: registered.append((lid, phone)))
    answer = {"response": {"numberExists": True, "id": "777@lid",
                           "phoneNumber": {"_serialized": "555193050236@c.us"}}}
    monkeypatch.setattr(number_lookup, "api_get",
                        lambda url, **k: N(status_code=200, json=lambda: answer))
    assert number_lookup.resolve_typed_number(mw, "5551993050236") == "555193050236@s.whatsapp.net"
    assert registered == [("777@lid", "555193050236@s.whatsapp.net")]


def test_a_lid_answer_without_its_number_still_names_the_lid():
    """The Neonize bridge answered only the @lid (2026-12-09): dropping it
    made the typed form win, next to the person's own conversation."""
    assert number_lookup.typed_number_identity(body("123456789012345:3@lid")) == (
        "", "123456789012345@lid")


def lid_only_mw(monkeypatch, chats=None, lid_to_phone=None):
    registered = []
    mw = N(wpp_server="http://127.0.0.1", wpp_port=6300, token="t",
           chats=chats or {}, _lid_to_phone=lid_to_phone or {},
           register_jid_mapping=lambda lid, phone: registered.append((lid, phone)))
    monkeypatch.setattr(number_lookup, "api_get",
                        lambda url, **k: N(status_code=200, json=lambda: body("777@lid")))
    return mw, registered


def test_the_lookup_itself_names_the_lid_alone_and_registers_nothing(monkeypatch):
    mw, registered = lid_only_mw(monkeypatch)
    assert number_lookup.lookup_typed_number(mw, "5555981072316") == ("", "777@lid")
    assert registered == []


def test_a_lid_only_answer_opens_the_number_already_bridged_to_it(monkeypatch):
    mw, registered = lid_only_mw(
        monkeypatch, lid_to_phone={"777@lid": "555581072316@s.whatsapp.net"})
    assert number_lookup.resolve_typed_number(mw, "5555981072316") == "555581072316@s.whatsapp.net"
    assert registered == []


def test_a_lid_only_answer_opens_the_conversation_kept_under_the_lid(monkeypatch):
    mw, _ = lid_only_mw(monkeypatch, chats={"777@lid": {"remoteJid": "777@lid"}})
    assert number_lookup.resolve_typed_number(mw, "5555981072316") == "777@lid"


def test_a_lid_only_answer_unknown_here_keeps_the_typed_number(monkeypatch):
    mw, _ = lid_only_mw(monkeypatch)
    assert number_lookup.resolve_typed_number(mw, "5555981072316") == ""
