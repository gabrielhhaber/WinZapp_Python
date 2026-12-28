"""What happens while no WinZapp is connected reaches the next one that is."""
import asyncio
from types import SimpleNamespace

import pytest
import socketio

import pending_events
from test_socketio_rooms import _bridge, _token, _wait, sessions  # noqa: F401 (fixture)


class Sio:
    def __init__(self):
        self.room, self.sent, self.on_emit = set(), [], None
        self.manager = SimpleNamespace(
            get_participants=lambda ns, room: iter([(sid, sid) for sid in self.room]))

    async def emit(self, event, data, room=None):
        if self.on_emit:
            self.on_emit(event, data)
        self.sent.append((event, data))


@pytest.fixture(autouse=True)
def no_settling(monkeypatch):
    monkeypatch.setattr(pending_events, "SETTLE_SECONDS", 0)


def run(coroutine):
    return asyncio.run(coroutine)


def test_with_a_client_events_go_straight_out():
    sio, pending = Sio(), pending_events.PendingEvents()
    sio.room.add("s")
    run(pending.send(sio, "a", "onack", 1))
    assert sio.sent == [("onack", 1)] and len(pending) == 0


def test_only_what_stays_true_is_kept():
    async def go():
        sio, pending = Sio(), pending_events.PendingEvents()
        for event in ("received-message", "incomingcall", "onpresencechanged",
                      "session-logged", "groups.update"):
            await pending.send(sio, "a", event, event)
        assert [e for e, _ in sio.sent] == ["incomingcall", "onpresencechanged",
                                            "session-logged"]
        sio.sent.clear()
        sio.room.add("s")
        await pending.release(sio, "a")
        assert [e for e, _ in sio.sent] == ["received-message", "groups.update"]
    run(go())


def test_an_event_during_the_release_goes_after_the_older_ones():
    async def go():
        sio, pending = Sio(), pending_events.PendingEvents()
        for n in range(60):
            await pending.send(sio, "a", "onack", n)
        sio.room.add("s")
        release = asyncio.ensure_future(pending.release(sio, "a"))
        await asyncio.sleep(0)
        await pending.send(sio, "a", "onack", 60)
        await release
        assert [d for _, d in sio.sent] == list(range(61)) and len(pending) == 0
    run(go())


def test_a_client_that_leaves_half_way_loses_nothing_that_was_waiting():
    async def go():
        sio, pending = Sio(), pending_events.PendingEvents()
        for n in range(5):
            await pending.send(sio, "a", "onack", n)
        sio.room.add("s")
        sio.on_emit = lambda e, n: sio.room.clear() if n == 1 else None
        await pending.release(sio, "a")
        assert len(pending) == 3
        sio.on_emit = None
        sio.room.add("s2")
        await pending.release(sio, "a")
        assert [d for _, d in sio.sent] == list(range(5))
    run(go())


def test_an_event_that_cannot_be_sent_does_not_block_the_rest():
    async def go():
        sio, pending = Sio(), pending_events.PendingEvents()
        for n in range(3):
            await pending.send(sio, "a", "onack", n)
        sio.room.add("s")

        def refuse(event, n):
            if n == 0:
                raise TypeError("not serializable")
        sio.on_emit = refuse
        await pending.release(sio, "a")
        assert [d for _, d in sio.sent] == [1, 2]
    run(go())


def test_the_wait_is_bounded_and_drops_the_oldest():
    async def go():
        sio, pending = Sio(), pending_events.PendingEvents(limit=3)
        for n in range(5):
            await pending.send(sio, "a", "onack", n)
        sio.room.add("s")
        await pending.release(sio, "a")
        assert [d for _, d in sio.sent] == [2, 3, 4]
    run(go())


def test_an_account_that_leaves_takes_its_events_with_it():
    async def go():
        sio, pending = Sio(), pending_events.PendingEvents()
        await pending.send(sio, "a", "onack", 1)
        pending.clear()
        sio.room.add("s")
        await pending.release(sio, "a")
        assert sio.sent == []
    run(go())


@pytest.mark.asyncio
async def test_a_real_socket_that_connects_late_gets_them_in_order(tmp_path, sessions):  # noqa: F811
    """The bridge resumed the account by itself; the window opened later."""
    client, secret = await _bridge(tmp_path)
    sio = None
    try:
        token = _token(secret, "a")
        assert (await client.get(f"/api/{token}/status-session")).status == 200
        session = sessions[0]
        for n in range(3):
            session.emit("received-message", {"session": "a", "n": n})
        session.emit("incomingcall", {"session": "a"})
        await _wait(lambda: len(session.pending_events) == 3)

        got, calls = [], []
        sio = socketio.AsyncClient()
        sio.on("received-message", lambda data: got.append(data["n"]))
        sio.on("incomingcall", calls.append)
        await sio.connect(str(client.make_url("/")), socketio_path="socket.io",
                          auth={"token": token, "session": "a"}, headers={"apikey": token})
        await _wait(lambda: len(got) == 3)
        session.emit("received-message", {"session": "a", "n": 3})
        await _wait(lambda: len(got) == 4)
        assert got == [0, 1, 2, 3] and calls == []
    finally:
        if sio is not None:
            await sio.disconnect()
        await client.close()
