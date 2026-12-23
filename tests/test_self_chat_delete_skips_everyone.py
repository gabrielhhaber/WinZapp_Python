"""Issue #73: "Delete for everyone" in the self-chat ("Me — messages to
yourself") only ever removed the message locally — WhatsApp's revoke is a
no-op there (there's no one else to delete it for), so the message stayed
on every other linked device and reappeared in WinZapp itself after the
next resync, while the app had told the user it was gone for everyone.

_on_menu_delete_message() detects the self-chat up front and skips the
whole "delete for me / for everyone" dialog entirely, going straight to a
plain local delete (delete_message_for_me) — matching the reporter's own
suggested fix.

Issue #95: that self-chat path used to fire with zero confirmation at all.
It now shows a plain Delete/Cancel prompt (_confirm_local_only_delete) —
no scope choice, since "for everyone" was never real here, just a yes/no on
the delete itself — before actually deleting.

ConversationsPanel is a wx.Panel and can't be instantiated without a
running wx.App, so wx.MessageDialog (the confirmation) is faked below
rather than exercised for real — unlike the non-self-chat path, which is
left untested here since it builds a real modal dialog.
"""

import threading

import wx

from ui.conversations import ConversationsPanel


class _FakeI18n:
    def t(self, key):
        return key


class _FakeMainWindow:
    def __init__(self, is_self_chat):
        self._is_self_chat = is_self_chat
        self.delete_for_me_calls = []
        self.delete_for_everyone_calls = []
        self.applied_revokes = []
        self.output_calls = []
        self.i18n = _FakeI18n()

    def output(self, message, interrupt=False):
        self.output_calls.append((message, interrupt))

    def _is_self_jid(self, jid):
        return self._is_self_chat

    def delete_message_for_me(self, jid, key, delete_media=True):
        self.delete_for_me_calls.append((jid, key))
        return True

    def delete_message_for_everyone(self, jid, key, delete_media=True):
        self.delete_for_everyone_calls.append((jid, key))
        return True

    def _apply_remote_revoke(self, existing, incoming, jid):
        self.applied_revokes.append((existing, incoming, jid))
        existing["messageType"] = incoming["messageType"]
        existing["message"] = incoming["message"]
        return True


class _Stub:
    _on_menu_delete_message      = ConversationsPanel._on_menu_delete_message
    _delete_message_for_me_only  = ConversationsPanel._delete_message_for_me_only
    _delete_message_for_everyone_keep_row = ConversationsPanel._delete_message_for_everyone_keep_row
    _apply_confirmed_revoke       = ConversationsPanel._apply_confirmed_revoke
    _on_bulk_delete_for_everyone_done = ConversationsPanel._on_bulk_delete_for_everyone_done
    _confirm_local_only_delete   = ConversationsPanel._confirm_local_only_delete
    _confirm_local_delete = ConversationsPanel._confirm_local_delete
    _add_delete_media_checkbox = ConversationsPanel._add_delete_media_checkbox
    _delete_target_jid           = ConversationsPanel._delete_target_jid
    _is_separator                = ConversationsPanel._is_separator
    _is_system_event             = lambda self, msg: False

    def __init__(self, jid, is_self_chat, key_jid=None):
        self.main_window = _FakeMainWindow(is_self_chat)
        # key_jid differs from the chat's own JID only for a self-chat
        # artifact record whose key was never rewritten (see
        # ConversationsPanel._delete_target_jid).
        msg = {"key": {"id": "m1", "fromMe": True,
                       "remoteJid": key_jid if key_jid is not None else jid}}
        self._sorted_messages = [msg]
        self.conversation = {"remoteJid": jid}
        self.removed_ids = []

    def remove_messages_by_id(self, ids, focus_previous=False):
        self.removed_ids.append(set(ids))


SELF_JID = "5511999999999@s.whatsapp.net"


def _run_and_join_threads(fn):
    """_delete_message_for_me_only()/the "everyone" path fire a background
    daemon thread — join whatever's alive afterward so assertions don't race
    it."""
    before = set(threading.enumerate())
    fn()
    for t in set(threading.enumerate()) - before:
        t.join(timeout=2)


class TestSelfChatSkipsTheScopeDialog:
    def test_self_chat_deletes_locally_only_after_a_plain_confirm(self, monkeypatch):
        monkeypatch.setattr(wx, "MessageDialog",
                             lambda *a, **k: _FakeMessageDialog(wx.ID_OK))
        stub = _Stub(SELF_JID, is_self_chat=True)

        _run_and_join_threads(lambda: stub._on_menu_delete_message(0))

        assert stub.removed_ids == [{"m1"}]
        assert len(stub.main_window.delete_for_me_calls) == 1
        assert stub.main_window.delete_for_everyone_calls == []

    def test_declining_the_confirmation_deletes_nothing(self, monkeypatch):
        monkeypatch.setattr(wx, "MessageDialog",
                             lambda *a, **k: _FakeMessageDialog(wx.ID_CANCEL))
        stub = _Stub(SELF_JID, is_self_chat=True)

        _run_and_join_threads(lambda: stub._on_menu_delete_message(0))

        assert stub.removed_ids == []
        assert stub.main_window.delete_for_me_calls == []
        assert stub.main_window.delete_for_everyone_calls == []

    def test_confirmation_offers_no_scope_choice(self, monkeypatch):
        """No radios, no "for everyone" option — just Delete/Cancel."""
        captured = {}

        class _CapturingDialog(_FakeMessageDialog):
            def __init__(self, parent, message, caption, style):
                super().__init__(wx.ID_OK)
                captured["message"] = message
                captured["caption"] = caption
                captured["style"] = style

            def SetOKCancelLabels(self, ok, cancel):
                captured["labels"] = (ok, cancel)

        monkeypatch.setattr(wx, "MessageDialog", _CapturingDialog)
        stub = _Stub(SELF_JID, is_self_chat=True)

        _run_and_join_threads(lambda: stub._on_menu_delete_message(0))

        assert captured["message"] == "delete_msg_confirm"
        assert captured["caption"] == "delete_message"
        assert captured["labels"] == ("delete_msg_confirm_yes", "cancel")
        # Escape has to dismiss it — wxMSW only allows the native dialog to be
        # cancelled when wx.CANCEL is in the style — and the destructive
        # button must not be the default, since this prompt is one keystroke
        # away from a focused message.
        assert captured["style"] & wx.CANCEL
        assert captured["style"] & wx.CANCEL_DEFAULT


class _FakeMessageDialog:
    def __init__(self, result):
        self._result = result

    def SetOKCancelLabels(self, ok, cancel):
        pass

    def ShowModal(self):
        return self._result

    def Destroy(self):
        pass


class TestTheDeleteIsAddressedAtTheChat:
    """A self-chat record can still carry the raw "<my digits>@g.us" artifact
    JID in its key: _redirect_self_chat_artifact() files it under my_jid and
    deduplicate_chats()'s Pass 0a merges a stored phantom chat's records into
    the "Me" chat, and neither rewrites the key. Deleting against that key
    builds phone="<my digits>@g.us", isGroup=True server-side — a chat that
    does not exist — so the message came back on the next resync, which is
    exactly the issue #73 symptom this path exists to fix."""

    ARTIFACT_JID = "5511999999999@g.us"

    def test_an_unrewritten_artifact_key_is_deleted_against_the_chat(self, monkeypatch):
        monkeypatch.setattr(wx, "MessageDialog",
                             lambda *a, **k: _FakeMessageDialog(wx.ID_OK))
        stub = _Stub(SELF_JID, is_self_chat=True, key_jid=self.ARTIFACT_JID)

        _run_and_join_threads(lambda: stub._on_menu_delete_message(0))

        (jid, _key), = stub.main_window.delete_for_me_calls
        assert jid == SELF_JID

    def test_an_ordinary_chat_still_resolves_from_the_message_key(self, monkeypatch):
        """The override is deliberately narrow — outside the "Me" chat the
        key keeps deciding, exactly as before."""
        monkeypatch.setattr(wx, "MessageDialog",
                             lambda *a, **k: _FakeMessageDialog(wx.ID_OK))
        stub = _Stub("group@g.us", is_self_chat=False)
        stub._sorted_messages[0]["key"]["remoteJid"] = "group@g.us"

        _run_and_join_threads(lambda: stub._delete_message_for_me_only(
            stub._sorted_messages[0], "m1", 0
        ))

        (jid, _key), = stub.main_window.delete_for_me_calls
        assert jid == "group@g.us"



class TestDeleteForEveryoneKeepsTheRow:
    def test_single_revoke_calls_api_without_removing_local_row(self, monkeypatch):
        monkeypatch.setattr(
            "ui.conversations.wx.CallAfter",
            lambda fn, *a, **kw: fn(*a, **kw),
        )
        stub = _Stub("5511888888888@s.whatsapp.net", is_self_chat=False)
        msg = stub._sorted_messages[0]

        _run_and_join_threads(
            lambda: stub._delete_message_for_everyone_keep_row(
                msg, "5511888888888@s.whatsapp.net"
            )
        )

        assert len(stub.main_window.delete_for_everyone_calls) == 1
        assert stub.main_window.delete_for_me_calls == []
        assert stub.removed_ids == []
        assert msg["messageType"] == "protocolMessage"
        assert msg["message"]["protocolMessage"] == {"type": 3, "key": "m1"}
        assert len(stub.main_window.applied_revokes) == 1

    def test_confirmed_revoke_uses_same_tombstone_as_live_event(self):
        stub = _Stub("group@g.us", is_self_chat=False)
        msg = stub._sorted_messages[0]

        stub._apply_confirmed_revoke(msg, "group@g.us")

        _, incoming, jid = stub.main_window.applied_revokes[0]
        assert jid == "group@g.us"
        assert incoming["key"]["id"] == "m1"
        assert incoming["messageType"] == "protocolMessage"
        assert incoming["message"]["protocolMessage"] == {"type": 3, "key": "m1"}

    def test_single_delete_handler_routes_everyone_to_keep_row_helper(self):
        import inspect

        source = inspect.getsource(ConversationsPanel._on_menu_delete_message)
        everyone = source[source.index("elif for_everyone:"):source.index(
            "else:\n            self._delete_message_for_me_only"
        )]
        assert "_delete_message_for_everyone_keep_row" in everyone
        assert "remove_messages_by_id" not in everyone
        assert "DeleteItem" not in everyone

    def test_bulk_delete_only_removes_effective_local_only_ids(self):
        import inspect

        source = inspect.getsource(ConversationsPanel._on_mass_delete_messages)
        assert "local_delete_ids = {" in source
        assert "if not (for_everyone and _can_delete_for_all(msg))" in source
        assert "self.remove_messages_by_id(local_delete_ids" in source
        assert "self.remove_messages_by_id(set(self.selected_messages)" not in source
        assert "ok = self.main_window.delete_message_for_everyone" in source
        assert "wx.CallAfter(self._apply_confirmed_revoke, msg, jid)" in source

    def test_bulk_delete_counts_failures_and_reports_them_not_a_flat_success(self):
        """The scope-choice dialog for a mixed selection is a real modal
        wx.Dialog (untested here, same as the test above) so this exercises
        the worker's bookkeeping by source inspection: a message that fails
        delete_message_for_everyone must be counted and handed to the
        reporting callback instead of vanishing under an unconditional
        "success_delete" announcement."""
        import inspect

        source = inspect.getsource(ConversationsPanel._on_mass_delete_messages)
        assert "failed = 0" in source
        assert "failed += 1" in source
        assert "wx.CallAfter(self._on_bulk_delete_for_everyone_done, failed, failed_for_me)" in source
        # The old unconditional announcement must be gone from this method;
        # _on_bulk_delete_for_everyone_done is the only place left that
        # speaks success, and only once failures are known to be zero.
        assert 'i18n.t("success_delete")' not in source


class TestBulkDeleteForEveryoneReportsFailures:
    """_on_bulk_delete_for_everyone_done() is the callback _delete_bg()
    hands the final failure count to, once every message in the batch has
    been attempted — it decides what the user is actually told."""

    def test_no_failures_speaks_the_success_message(self, monkeypatch):
        boxes = []
        monkeypatch.setattr("ui.conversations.wx.MessageBox",
                             lambda *a, **kw: boxes.append((a, kw)))
        stub = _Stub("5511888888888@s.whatsapp.net", is_self_chat=False)

        stub._on_bulk_delete_for_everyone_done(0)

        assert boxes == []
        assert stub.main_window.output_calls == [("success_delete", True)]

    def test_one_failure_out_of_a_batch_shows_a_message_box_not_success(self, monkeypatch):
        boxes = []
        monkeypatch.setattr("ui.conversations.wx.MessageBox",
                             lambda *a, **kw: boxes.append((a, kw)))
        stub = _Stub("5511888888888@s.whatsapp.net", is_self_chat=False)

        stub._on_bulk_delete_for_everyone_done(1)

        assert len(boxes) == 1
        (message, caption, style), _kw = boxes[0]
        assert message == "delete_for_everyone_bulk_failed"
        assert caption == "delete_message"
        assert style & wx.ICON_WARNING
        # The failure must not also be reported as a success.
        assert stub.main_window.output_calls == []
