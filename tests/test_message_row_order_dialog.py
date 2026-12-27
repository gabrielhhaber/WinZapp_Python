import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client"))

from ui.conversation_panel import row_order as ro  # noqa: E402


def _load():
    import importlib
    try:
        return importlib.import_module("ui.dialogs.message_row_order_dialog")
    except Exception as exc:  # no real wx in this environment
        import pytest
        pytest.skip(f"wx not available: {exc}")


class _I18n:
    def t(self, key):
        return {"replying_to": "replying to {name}", "status_read": "Read",
                "message_row_sample_body": "Hello"}.get(key, key)


def test_move_up_down_and_ends():
    m = _load()
    order = list(ro.NAME_FIRST)
    assert m.moved(order, 2, -1) == ([ro.SENDER, ro.MESSAGE, ro.REPLY, ro.TIME, ro.STATUS], 1)
    assert m.moved(order, 0, -1) == (order, 0)
    assert m.moved(order, 4, 1) == (order, 4)
    assert sorted(m.moved(order, 1, 1)[0]) == sorted(order)


def test_example_row_follows_the_order():
    m = _load()
    assert m.example_row(_I18n(), ro.NAME_FIRST) == "Milo, replying to Ana: Hello. 12:11, Read."
    assert m.example_row(_I18n(), ro.MESSAGE_FIRST) == "Hello. Milo, replying to Ana, 12:11, Read."
