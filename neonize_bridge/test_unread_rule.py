"""unread_rule.py: the bridge counts unread as WhatsApp does."""
import pytest

import unread_rule


@pytest.mark.parametrize(("w", "expected"), [
    ({"type": "chat", "fromMe": False}, True),
    ({"type": "ptt", "fromMe": False}, True),
    ({"type": "ciphertext", "fromMe": False}, True),
    ({"type": "revoked", "fromMe": False}, False),      # deleted for everyone
    ({"type": "gp2", "fromMe": False}, False),
    ({"type": "chat", "fromMe": True}, False),
    (None, False),
])
def test_what_counts(w, expected):
    assert unread_rule.counted(w) is expected


def test_a_deletion_does_not_raise_the_chat_date():
    calls = []

    class Db:
        def on_arrival(self, *args):
            calls.append(args)

    unread_rule.arrive(Db(), "c", {"type": "revoked", "t": 9})
    assert calls == []
    unread_rule.arrive(Db(), "c", {"type": "chat", "t": 9, "fromMe": False})
    assert calls == [("c", 9, False)]
