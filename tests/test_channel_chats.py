"""core/channel_chats.py: followed channels added to the chat listing."""
from core import channel_chats as cc
from core import channels as ch


def channel(jid, role="subscriber", created=1700000000, muted=False, name="Canal"):
    return ch.Channel(jid=jid, name=name, description="", followers=None, verified=False,
                      role=role, muted=muted, invite="", created=created)


def test_only_followed_and_missing_channels_become_rows():
    followed = [channel("1@newsletter"), channel("2@newsletter"),
                channel("3@newsletter", role="guest")]
    rows = cc.missing_channel_rows(followed, {"1@newsletter"})
    assert [r["id"]["_serialized"] for r in rows] == ["2@newsletter"]
    assert rows[0]["t"] == 1700000000 and rows[0]["name"] == "Canal"


def test_a_row_always_has_activity_and_a_muted_channel_is_muted():
    row = cc.missing_channel_rows([channel("1@newsletter", created=0, muted=True)], [])[0]
    assert row["t"] == 1 and row["muteExpiration"] == -1


def test_the_listing_gets_the_rows_and_a_failed_read_changes_nothing(monkeypatch):
    data = [{"id": {"_serialized": "1@newsletter"}}, {"id": "5@s.whatsapp.net"}]
    monkeypatch.setattr(ch, "list_channels",
                        lambda c: [channel("1@newsletter"), channel("2@newsletter")])
    assert cc.add_followed_channels(("h", 1, "t"), data) == 1
    assert data[-1]["id"]["_serialized"] == "2@newsletter"

    def boom(c):
        raise ValueError("channels_unavailable")
    monkeypatch.setattr(ch, "list_channels", boom)
    assert cc.add_followed_channels(("h", 1, "t"), data) == 0 and len(data) == 3


def test_non_dict_rows_are_tolerated(monkeypatch):
    monkeypatch.setattr(ch, "list_channels", lambda c: [channel("2@newsletter")])
    data = [None, "x", {"id": None}]
    assert cc.add_followed_channels(("h", 1, "t"), data) == 1
