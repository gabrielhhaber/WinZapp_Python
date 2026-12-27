"""The virtual buffer's custom chat announcement: the pure model
(core/vb_chat_announcement.py) and the text read for a chat
(main_window/vb_chat_text.py), on a plain stub. No window is created."""

from core import vb_chat_announcement as ann
from main_window.vb_chat_text import custom_chat_text

_EN = {
    "unread_message": "unread message",
    "unread_messages": "unread messages",
    "archived_suffix": "Archived",
    "pinned_suffix": "Pinned",
    "muted": "Muted",
    "blocked": "Blocked",
    "selected_suffix": "selected",
    "unknown_contact": "Unknown",
    "unnamed_participant": "Unnamed",
    "unknown_group": "Unknown group",
    "self_chat_name": "You",
    "of": "of",
}


# ── the model ────────────────────────────────────────────────────────────────

def test_mode_defaults_to_the_conversation_list():
    assert ann.announcement_mode({}) == ann.LIST
    assert ann.announcement_mode(None) == ann.LIST
    assert ann.announcement_mode({"accessibility": {ann.MODE_SETTING: "bogus"}}) == ann.LIST
    assert ann.announcement_mode({"accessibility": {ann.MODE_SETTING: "custom"}}) == ann.CUSTOM


def test_default_fields_are_name_unread_activity():
    assert ann.fields_from_settings({}) == ["name", "unread", "activity"]
    assert ann.normalize_fields("junk") == ["name", "unread", "activity"]


def test_normalize_keeps_order_drops_unknown_and_duplicates():
    assert ann.normalize_fields(["unread", "x", "name", "unread", "muted"]) == [
        "unread", "name", "muted"]


def test_the_name_is_always_read_first_when_missing():
    assert ann.normalize_fields(["unread"]) == ["name", "unread"]
    assert ann.normalize_fields([]) == ["name"]


def test_dialog_rows_put_the_chosen_first_then_the_rest_in_default_order():
    order, checked = ann.dialog_rows(["unread", "name"])
    assert order == ["unread", "name", "activity", "preview", "pinned",
                     "muted", "archived", "blocked", "position"]
    assert checked == {"unread", "name"}


def test_fields_from_dialog_keeps_checked_in_list_order_and_the_name():
    order = ["muted", "unread", "name", "activity"]
    assert ann.fields_from_dialog(order, {"muted", "unread"}) == ["name", "muted", "unread"]
    assert ann.fields_from_dialog(order, {"muted", "name"}) == ["muted", "name"]


def test_compose_skips_empty_parts():
    assert ann.compose(["name", "unread", "activity"],
                       {"name": "Ana", "unread": "", "activity": "typing..."}) == "Ana, typing..."


# ── the text read for a chat ─────────────────────────────────────────────────

class _I18n:
    def t(self, key):
        return _EN[key]


class _Panel:
    def __init__(self, chats, names):
        self.chats_list = chats
        self.chat_names = names
        self._search_archived_jids = set()
        self.selected_chats = set()


class _Owner:
    def __init__(self, panel, mode="custom", fields=None, typing=(),
                 pinned=(), muted=(), blocked=()):
        accessibility = {ann.MODE_SETTING: mode}
        if fields is not None:
            accessibility[ann.FIELDS_SETTING] = fields
        self.settings = {"accessibility": accessibility,
                         "user_interface": {"mark_unsaved_contacts": False}}
        self.i18n = _I18n()
        self.conversations_panel = panel
        self._typing, self._pinned, self._muted, self._blocked = (
            set(typing), set(pinned), set(muted), set(blocked))
        self.preview_calls = 0
        self.presence_calls = []

    def _normalize_jid(self, jid):
        return jid.replace("@c.us", "@s.whatsapp.net")

    def _presence_label_for_chat(self, norm, is_group, resolve_missing=True):
        self.presence_calls.append((norm, is_group, resolve_missing))
        return "typing..." if norm in self._typing else ""

    def _last_msg_preview(self, chat):
        self.preview_calls += 1
        return f"last: {chat['last']}"

    def is_chat_pinned(self, jid):
        return jid in self._pinned

    def is_chat_muted(self, jid):
        return jid in self._muted

    def is_contact_blocked(self, jid):
        return jid in self._blocked


def _chat(user, unread=0, last="hi"):
    return {"remoteJid": f"{user}@c.us", "unreadCount": unread, "last": last,
            "messages": {"messages": {"records": [{}] * max(unread, 1)}}}


ANA = "ana@s.whatsapp.net"


def _owner(**kw):
    panel = _Panel([_chat("ana", unread=5)], ["Ana"])
    return _Owner(panel, **kw), panel


def test_list_mode_reads_the_row_as_shown():
    owner, panel = _owner(mode="list")
    assert custom_chat_text(owner, panel, 0) is None


def test_default_custom_reads_name_unread_and_typing_without_resolving():
    owner, panel = _owner(typing=[ANA])
    assert custom_chat_text(owner, panel, 0) == "Ana, 5 unread messages, typing..."
    assert owner.presence_calls == [(ANA, False, False)]
    assert owner.preview_calls == 0


def test_custom_follows_the_chosen_order_and_only_checked_parts():
    owner, panel = _owner(fields=["unread", "muted", "name", "preview"],
                          muted=[ANA], pinned=[ANA])
    assert custom_chat_text(owner, panel, 0) == "5 unread messages, Muted, Ana, last: hi"
    assert owner.presence_calls == []


def test_states_that_are_off_say_nothing():
    owner, panel = _owner(fields=["name", "pinned", "muted", "blocked", "archived", "activity"])
    assert custom_chat_text(owner, panel, 0) == "Ana"


def test_states_that_are_on_are_read():
    owner, panel = _owner(fields=["name", "pinned", "blocked", "archived"],
                          pinned=[ANA], blocked=[ANA])
    panel._search_archived_jids.add("ana@c.us")
    assert custom_chat_text(owner, panel, 0) == "Ana, Pinned, Blocked, Archived"


def test_a_selected_chat_still_says_so():
    owner, panel = _owner(fields=["name"])
    panel.selected_chats.add("ana@c.us")
    assert custom_chat_text(owner, panel, 0) == "Ana selected"


def test_a_lid_chat_reads_the_typing_kept_under_its_phone_jid():
    # on_presence_update keys typing by the phone JID, not the @lid row.
    panel = _Panel([{"remoteJid": "77@lid", "unreadCount": 0}], ["Ana"])
    owner = _Owner(panel, fields=["name", "activity"], typing=[ANA])
    owner._lid_to_phone = {"77@lid": ANA}
    assert custom_chat_text(owner, panel, 0) == "Ana, typing..."


def test_position_is_the_row_among_the_chats_shown():
    panel = _Panel([_chat("bob"), _chat("ana", unread=5), _chat("cid")], ["Bob", "Ana", "Cid"])
    owner = _Owner(panel, fields=["name", "unread", "position"])
    assert custom_chat_text(owner, panel, 1) == "Ana, 5 unread messages, 2 of 3"
    assert custom_chat_text(owner, panel, 0) == "Bob, 1 of 3"


def test_position_is_off_by_default_and_can_go_first():
    assert "position" not in ann.DEFAULT_FIELDS
    owner, panel = _owner(fields=["position", "name"])
    assert custom_chat_text(owner, panel, 0) == "1 of 1, Ana"


def test_a_row_out_of_range_falls_back_to_the_list():
    owner, panel = _owner()
    assert custom_chat_text(owner, panel, 3) is None
    assert custom_chat_text(owner, panel, -1) is None


class _ChatList:
    def GetItemText(self, row, col):
        return f"list row {row}"


def test_the_chat_keys_read_the_custom_text_or_the_list_row():
    from main_window.virtual_buffer_chats import VirtualBufferChatsMixin

    _, panel = _owner()
    panel.conversations_list = _ChatList()

    class _Window(_Owner, VirtualBufferChatsMixin):
        pass

    say = VirtualBufferChatsMixin._virtual_buffer_chat_text
    assert say(_Window(panel, fields=["name", "unread"]), 0) == "Ana, 5 unread messages"
    assert say(_Window(panel, mode="list"), 0) == "list row 0"
    assert say(_Window(panel, fields=["name"]), None) == ""
