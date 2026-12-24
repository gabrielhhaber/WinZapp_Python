"""Tests for the "no messages" placeholder being removed when a message lands.

An empty conversation shows a placeholder row ("Nenhuma mensagem nesta
conversa") that is a sentinel, not a message. Every send/receive path appends
straight to _sorted_messages and the list control, so the first message in an
empty conversation used to arrive *below* a placeholder still claiming the
conversation was empty — a row a screen reader then reads out on the way past.

_clear_empty_placeholder() drops it, and every append path calls it first.
Because it is a sentinel, removing it also shifts the unread separator's row
index, which is why the recompute is part of the same operation.

ConversationsPanel is a wx.Panel and cannot be instantiated without a running
wx.App, so the methods under test run against a stub — same approach as
tests/test_unread_separator_reuse.py, whose fake list control this mirrors.
"""

import pytest

from ui.conversations import ConversationsPanel


class _FakeMessagesList:
    def __init__(self, items=None):
        self.items = list(items or [])

    def DeleteItem(self, pos):
        del self.items[pos]

    def Append(self, row):
        self.items.append(row[0])


class _Stub:
    _clear_empty_placeholder = ConversationsPanel._clear_empty_placeholder
    _recompute_unread_sep_idx = ConversationsPanel._recompute_unread_sep_idx
    _is_separator = ConversationsPanel._is_separator

    def __init__(self, sorted_messages, items=None, sep_idx=-1):
        self._sorted_messages = sorted_messages
        self.messages_list = _FakeMessagesList(
            items if items is not None else [str(m) for m in sorted_messages]
        )
        self._unread_sep_idx = sep_idx


def _placeholder():
    return {"_type": "empty_placeholder"}


def _sep(count=2):
    return {"_type": "unread_separator", "count": count}


def _msg(msg_id):
    return {"key": {"id": msg_id, "fromMe": False}, "messageType": "conversation"}


class TestPlaceholderRemoval:
    def test_placeholder_is_dropped_from_both_the_model_and_the_list(self):
        panel = _Stub([_placeholder()], items=["sem mensagens"])

        panel._clear_empty_placeholder()

        assert panel._sorted_messages == []
        assert panel.messages_list.items == []

    def test_a_conversation_with_messages_is_untouched(self):
        panel = _Stub([_msg("A"), _msg("B")], items=["A", "B"])

        panel._clear_empty_placeholder()

        assert len(panel._sorted_messages) == 2
        assert panel.messages_list.items == ["A", "B"]

    def test_an_empty_list_does_not_crash(self):
        panel = _Stub([], items=[])

        panel._clear_empty_placeholder()   # must not raise

        assert panel._sorted_messages == []

    def test_only_the_first_row_counts_as_the_placeholder(self):
        """The placeholder is only ever row 0. A sentinel further down is not
        it, and must not be silently deleted."""
        panel = _Stub([_msg("A"), _placeholder()], items=["A", "sem mensagens"])

        panel._clear_empty_placeholder()

        assert len(panel._sorted_messages) == 2
        assert panel.messages_list.items == ["A", "sem mensagens"]

    def test_a_non_dict_row_does_not_crash(self):
        panel = _Stub(["nao é um dict"], items=["x"])

        panel._clear_empty_placeholder()   # must not raise

        assert len(panel._sorted_messages) == 1


class TestSeparatorIndexFollows:
    def test_the_unread_separator_index_is_recomputed(self):
        """Deleting row 0 shifts every row above the separator down by one —
        a stale index would leave Alt+3 pointing at the wrong row."""
        panel = _Stub(
            [_placeholder(), _sep(), _msg("A")],
            items=["sem mensagens", "__sep__", "A"],
            sep_idx=1,
        )

        panel._clear_empty_placeholder()

        assert panel._unread_sep_idx == 0
        assert panel.messages_list.items == ["__sep__", "A"]

    def test_no_separator_leaves_the_index_at_minus_one(self):
        panel = _Stub([_placeholder(), _msg("A")], items=["sem mensagens", "A"], sep_idx=-1)

        panel._clear_empty_placeholder()

        assert panel._unread_sep_idx == -1


class TestAppendPathsCallIt:
    @pytest.mark.parametrize("method_name", [
        "on_incoming_message",
        # The text send's append path (on_send_message() and the virtual
        # buffer's quick composer both reach it).
        "_queue_text_message",
        "_send_voice_message",
        "_send_attachment_file",
        # A contact and a poll, chosen in a window.
        "_append_pending_row",
    ])
    def test_every_append_path_clears_the_placeholder_first(self, method_name):
        """Each of these appends a row; appending onto a placeholder is the
        bug. Checked at source level because driving these methods whole needs
        a live wx.App and a WhatsApp session."""
        import inspect

        src = inspect.getsource(getattr(ConversationsPanel, method_name))
        assert "_clear_empty_placeholder()" in src, (
            f"{method_name} appends to the messages list without clearing the "
            f"'no messages' placeholder first"
        )


class TestTheChatOpenWhenTheWindowWas:
    """A notification can open another chat behind an attachment's window."""

    def _panel(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        window = SimpleNamespace(message_queue=SimpleNamespace(enqueue=Mock()),
                                 mark_conversation_as_read=Mock(), _schedule_set_chats=Mock())
        panel = SimpleNamespace(
            main_window=window, conversation={"remoteJid": "1@s.whatsapp.net"},
            _quoted_message={"key": {"id": "Q"}, "message": {"conversation": "oi"}},
            _sorted_messages=[], _on_cancel_reply=Mock(), _register_virtual_msg=Mock(),
            _clear_empty_placeholder=Mock(), _render_message_line=lambda m: "row",
            messages_list=SimpleNamespace(EnsureVisible=Mock()))
        panel._append_pending_row = lambda m: ConversationsPanel._append_pending_row(panel, m)
        return panel

    @pytest.mark.parametrize("moved", [False, True])
    def test_a_contact_goes_to_the_chat_it_was_chosen_for(self, monkeypatch, moved):
        import ui.conversation_panel.text_sending as text_sending
        import ui.dialogs.attach_contact_dialog as dialogs
        import wx

        panel, rows, bruno = self._panel(), [], {"key": {"id": "BRUNO"}}
        reply = panel._quoted_message
        monkeypatch.setattr(text_sending, "append_message_row", lambda p, line: rows.append(line))
        monkeypatch.setattr(text_sending, "message_row_count", lambda p: len(rows))

        class Dialog:
            selected_contact = {"pushName": "Carla", "remoteJid": "3@s.whatsapp.net"}

            def __init__(self, window):
                pass

            def ShowModal(self):
                if moved:
                    panel.conversation = {"remoteJid": "2@s.whatsapp.net"}
                    panel._quoted_message = bruno
                return wx.ID_OK

            def Destroy(self):
                pass
        monkeypatch.setattr(dialogs, "AttachContactDialog", Dialog)
        ConversationsPanel._on_attach_contact(panel, None)
        (pending,) = panel.main_window.message_queue.enqueue.call_args.args
        assert pending.jid == "1@s.whatsapp.net" and pending.quoted is reply
        assert rows == ([] if moved else ["row"])
        assert panel._on_cancel_reply.called is not moved

    @pytest.mark.parametrize("open_chat,dismissed", [("1@s.whatsapp.net", True),
                                                     ("2@s.whatsapp.net", False)])
    def test_only_the_chat_written_to_loses_its_unread_separator(self, open_chat, dismissed):
        from types import SimpleNamespace
        from unittest.mock import Mock

        panel = SimpleNamespace(
            _unread_sep_idx=3, _dismiss_unread_separator=Mock(), _first_unread_msg_id="F",
            _first_unread_count=2, conversation={"remoteJid": open_chat},
            main_window=SimpleNamespace(get_chat=lambda jid: None))
        ConversationsPanel._register_virtual_msg(
            panel, {"key": {"remoteJid": "1@s.whatsapp.net"}, "_local_id": "L"})
        assert panel._dismiss_unread_separator.called is dismissed
        assert panel._first_unread_msg_id == (None if dismissed else "F")
