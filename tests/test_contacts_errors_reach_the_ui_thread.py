"""The contacts error boxes open on the UI thread.

get_contacts() and get_remote_contacts() run on worker threads (the sync,
the five-minute contacts poll). Their error path called wx.MessageBox right
there, which runs wx off its own thread. They now hand the box to
wx.CallAfter, with the text built where format_exc() still sees the error.
"""

import ast
import inspect
import textwrap

from main_window.contacts import ContactsMixin


def _direct_message_boxes(method):
    tree = ast.parse(textwrap.dedent(inspect.getsource(method)))
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "MessageBox"):
            found.append(node.lineno)
    return found


def _call_after_message_boxes(method):
    tree = ast.parse(textwrap.dedent(inspect.getsource(method)))
    return [node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "CallAfter" and node.args
            and isinstance(node.args[0], ast.Attribute) and node.args[0].attr == "MessageBox"]


def test_get_contacts_hands_its_box_to_the_ui_thread():
    assert not _direct_message_boxes(ContactsMixin.get_contacts)
    assert _call_after_message_boxes(ContactsMixin.get_contacts)


def test_get_remote_contacts_hands_its_box_to_the_ui_thread():
    assert not _direct_message_boxes(ContactsMixin.get_remote_contacts)
    assert _call_after_message_boxes(ContactsMixin.get_remote_contacts)


def test_the_error_text_is_built_before_the_hand_over(monkeypatch):
    """format_exc() must run inside the except block, not later on the UI
    thread, where there is no exception any more."""
    calls = []
    monkeypatch.setattr("main_window.contacts.wx.CallAfter",
                        lambda fn, *args, **kwargs: calls.append(args))

    class _Db:
        def get_contacts(self):
            raise OSError("database is locked")

    class _Sound:
        def play(self):
            pass

    class _I18n:
        def t(self, key):
            return {"error": "{app_name} error"}.get(key, key)

    class _Host:
        get_contacts = ContactsMixin.get_contacts
        db = _Db()
        error_sound = _Sound()
        i18n = _I18n()
        app_name = "WinZapp"

    assert _Host().get_contacts() == {}
    assert calls and "database is locked" in calls[0][0]
