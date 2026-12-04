from core.group_media_history import load_media_records


class _Db:
    def __init__(self, messages):
        self.messages = messages
        self.calls = []

    def get_messages_asc(self, jid, limit=200, offset=0):
        self.calls.append((limit, offset))
        return self.messages[offset:offset + limit]


def _msgs(n_text, n_docs):
    text = [{"messageType": "conversation", "message": {"conversation": "oi"}}] * n_text
    docs = [{"messageType": "documentMessage", "id": i} for i in range(n_docs)]
    return text + docs  # the documents are the newest messages


def test_recent_media_is_kept_past_any_fixed_cap():
    db = _Db(_msgs(25, 3))
    out = load_media_records(db, "g@g.us", page_size=10)
    assert [m["id"] for m in out] == [0, 1, 2]
    assert db.calls == [(10, 0), (10, 10), (10, 20)]


def test_only_media_is_kept():
    out = load_media_records(_Db(_msgs(5, 0)), "g@g.us", page_size=10)
    assert out == []


def test_exact_multiple_of_page_size_terminates():
    out = load_media_records(_Db(_msgs(0, 20)), "g@g.us", page_size=10)
    assert len(out) == 20
