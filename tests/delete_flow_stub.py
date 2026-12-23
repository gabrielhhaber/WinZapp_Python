"""A panel with the real delete flow and a fake window, for the delete tests.

The methods are the real ones from ConversationsPanel, so what is tested is the
code that runs. The dialog is replaced through `answers`, the bridge by the
fake main window, which records every request it receives.
"""

import threading
from types import SimpleNamespace

import wx

from ui.conversation_panel.delete_dialog import DeleteDecision
from ui.conversations import ConversationsPanel

CHAT = "5511888888888@s.whatsapp.net"
GROUP = "120363000000000000@g.us"
SELF_JID = "5511999999999@s.whatsapp.net"

_REAL = (
    "_delete_messages", "_apply_confirmed_revoke", "_live_record", "_live_index", "_pending_revokes", "_finish_revoke", "_remove_keyless_row", "_carry_out_delete", "_send_delete_requests",
    "_report_delete_outcome", "_cancel_unsent_message", "_delete_context",
    "_delete_target_jid", "_announce_phone_delete_failed",
    "_delete_media_default", "_is_separator", "_on_menu_delete_message",
    "_on_mass_delete_messages",
)


class FakeMainWindow:
    def __init__(self, *, self_chat=False, admin=False, ui=None, accept_everyone=True,
                 accept_local=True):
        self._self_chat, self._admin = self_chat, admin
        self.accept_everyone, self.accept_local = accept_everyone, accept_local
        self.settings = {"user_interface": dict(ui or {})}
        self.i18n = SimpleNamespace(
            t=lambda key: key + " {count}" if key.endswith("bulk_failed") else key)
        self.local, self.everyone, self.applied, self.spoken = [], [], [], []

    def _is_self_jid(self, jid):
        return self._self_chat and not jid.endswith("@g.us")

    def _am_group_admin(self, chat):
        return self._admin

    def delete_message_for_me(self, jid, key, delete_media=True):
        self.local.append((jid, key["id"], delete_media))
        return self.accept_local

    def delete_message_for_everyone(self, jid, key, delete_media=True):
        self.everyone.append((jid, key["id"], delete_media))
        return self.accept_everyone

    def _apply_remote_revoke(self, existing, incoming, jid):
        self.applied.append(existing["key"]["id"])
        existing["messageType"] = "protocolMessage"
        existing.pop("_delete_requested", None)
        existing["message"] = incoming["message"]
        return True

    def output(self, text, interrupt=False):
        self.spoken.append(text)


class FlowPanel:
    for _name in _REAL:
        locals()[_name] = getattr(ConversationsPanel, _name)
    del _name

    def __init__(self, jid=CHAT, *, messages=(), **window):
        self.main_window = FakeMainWindow(**window)
        self.conversation = {"remoteJid": jid}
        self._sorted_messages = list(messages)
        self.selected_messages = set()
        self.removed, self.cancelled, self.asked = [], [], []
        self.focused = []
        self.messages_list = _List(self)
        self.answer = DeleteDecision(True, False, True)

    def _is_system_event(self, msg):
        return msg.get("messageType") == "groupNotification"

    def remove_messages_by_id(self, ids, focus_previous=False):
        self.removed.append(set(ids))
        self._sorted_messages = [m for m in self._sorted_messages
                                 if m["key"]["id"] not in ids]

    def _cancel_pending_message(self, msg, local_id, hold_for_echo=True):
        self.cancelled.append((local_id, hold_for_echo))
        self.remove_messages_by_id({msg["key"]["id"]})

    def _persist_message_local_flag(self, jid, msg):
        self.persisted = getattr(self, "persisted", []) + [(jid, msg["key"]["id"])]

    def _refresh_message_rows_by_ids(self, ids):
        pass


def message(message_id="m1", *, mine=True, jid=CHAT, age_seconds=60, **extra):
    import time
    m = {"key": {"id": message_id, "fromMe": mine, "remoteJid": jid},
         "messageType": "conversation",
         "messageTimestamp": int(time.time()) - age_seconds}
    m.update(extra)
    return m


def run_delete(panel, monkeypatch, fn, answer=None):
    """Run *fn* with the dialog answered, and wait for the request thread."""
    shown = []

    def fake_dialog(parent, i18n, plan, msgs, media_default):
        shown.append(plan)
        return answer if answer is not None else panel.answer

    monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog", fake_dialog)
    monkeypatch.setattr(wx, "CallAfter", lambda f, *a: f(*a))
    monkeypatch.setattr(wx, "MessageBox", lambda *a, **k: panel.asked.append(a[0]))
    before = set(threading.enumerate())
    result = fn()
    for t in set(threading.enumerate()) - before:
        t.join(timeout=3)
    return result, shown


class _List:
    """Just the list calls the flow makes; it follows the panel's rows."""

    def __init__(self, panel):
        self._panel = panel

    def DeleteItem(self, i):
        pass

    def GetItemCount(self):
        return len(self._panel._sorted_messages)

    def Select(self, i):
        pass

    def Focus(self, i):
        self._panel.focused.append(i)

    def EnsureVisible(self, i):
        pass
