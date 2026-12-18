"""The file, audio and menu actions of a starred message row.

Shared by the Alt+0 window (ui/dialogs/starred_messages.py) and the Starred
tab of the chat data (ui/dialogs/conversation_starred_tab.py), which list
messages as text rows. This class adds what the message list has and those
lists lacked: play a voice message, open or save a photo, video, audio or
document, and the message list's own context menu and shortcuts.

Nothing is reimplemented. A row of the chat that is the open conversation
takes the message list's real menu and keys through
ConversationsPanel.message_context_menu_for() / run_message_command(), as the
pinned messages window does. A row of another chat takes the handlers that
only read the message (play, open, save as, copy), and for everything that
needs the conversation (reply, forward, react, delete...) the window closes,
the conversation opens on the message and the command runs there. The
decisions are in core/starred_actions.py.

Enter still goes to the message in the conversation; Ctrl+Enter (the catalog's
``starred.activate``) plays the voice message or opens the file. Delete and
the star key take the star off.
"""

import logging

import wx

from core.starred_actions import (
    ACTIVATE, UNSTAR, activation_route, can_activate, can_open, can_save,
    chat_is_open, command_for, gone_after_action, row_key,
)
from core.conversation_view import conversation_in_view
from core.pinned_list import selection_within
from ui.optional_button import OptionalButton
from ui.accessible import AccessibleSaveAs, AccessibleStarredActivate
from ui.conversation_panel.copy_target import copy_method_for_message
from ui.conversation_panel.message_list import enter_transcribes
from ui.conversation_panel.message_list_proxy import command_id
from ui.shortcut_bindings import matches, popup_item_label, refresh_popup_shortcuts


class StarredRowActions:
    def __init__(self, mw, owner, listbox, *, selected, unstar, drop, leave):
        """*owner* is the window the actions' dialogs belong to; *selected()*
        the row's entry; *unstar()* the window's own "Remove star";
        *drop(entry)* takes a row out of the list; *leave(entry, then)* closes
        the window on the entry and runs *then* once the conversation shows
        it."""
        self._mw = mw
        self._owner = owner
        self._list = listbox
        self._selected = selected
        self._unstar = unstar
        self._drop = drop
        self._leave = leave
        self._menu_entry = None
        self._ids = {}              # menu item id -> what it does here
        self._item_ids = set()      # every item id of the menu popped up last
        self.play_btn = self.open_btn = self.save_btn = None

    # ── buttons ───────────────────────────────────────────────────────────

    def add_buttons(self, parent, row, *, screen):
        """The three buttons, after the window's own, in *row* (a sizer)."""
        i18n = self._mw.i18n
        self.play_btn = OptionalButton(
            parent, self._mw, screen, "starred_play_or_open", label=i18n.t("starred_play_or_open"))
        self.play_btn.SetAccessible(AccessibleStarredActivate())
        self.play_btn.Bind(wx.EVT_BUTTON, lambda _e: self.activate())
        self.open_btn = OptionalButton(
            parent, self._mw, screen, "starred_open_file", label=i18n.t("starred_open_file"))
        self.open_btn.Bind(wx.EVT_BUTTON, lambda _e: self.open_file())
        self.save_btn = OptionalButton(
            parent, self._mw, screen, "save_as", label=i18n.t("save_as"))
        self.save_btn.SetAccessible(AccessibleSaveAs())
        self.save_btn.Bind(wx.EVT_BUTTON, lambda _e: self.save())
        for button in (self.play_btn, self.open_btn, self.save_btn):
            row.Add(button, 0, wx.ALL, 4)

    def update_buttons(self):
        """Each button only for a row it can act on: a text message has no file,
        so the buttons would be dead controls in the Tab order."""
        entry = self._selected()
        message = entry.message if entry is not None else None
        usable = entry is not None and self.panel is not None
        for button, ok in ((self.play_btn, can_activate(message)),
                           (self.open_btn, can_open(message)),
                           (self.save_btn, can_save(message))):
            if button is not None:
                button.Enable(bool(usable and ok))

    # ── the panel ─────────────────────────────────────────────────────────

    @property
    def panel(self):
        return getattr(self._mw, "conversations_panel", None)

    def chat_open(self, entry) -> bool:
        panel = self.panel
        conversation = getattr(panel, "conversation", None) if panel is not None else None
        if not conversation or not conversation_in_view(panel):
            return False
        forms = getattr(self._mw, "_jid_address_forms", lambda jid: (jid,))(entry.jid)
        return chat_is_open(conversation.get("remoteJid", ""), entry.jid, forms)

    def _invoke(self, call):
        """Run a message list handler; a failure is logged, not swallowed by
        the modal loop (it would read as "the key does nothing")."""
        try:
            call()
        except Exception:
            logging.exception("[starred] row action failed")

    # ── direct actions: they read only the message ───────────────────────

    def activate(self, entry=None):
        """Ctrl+Enter: play or pause a voice message, show a photo or video,
        open a document; the message list's Enter for anything else."""
        entry = entry or self._selected()
        panel = self.panel
        if entry is None or panel is None:
            return
        message = entry.message
        route = activation_route(message, self.chat_open(entry),
                                 enter_transcribes(panel, message))
        if route == "toggle_audio":
            self._invoke(lambda: panel._toggle_audio_message_playback(message))
        elif route == "viewer":
            # The viewer is a window of its own; the panel's in-place player
            # draws behind this modal window, out of reach.
            self._invoke(lambda: panel.open_media_viewer_for_message(message))
        elif route == "open":
            self._invoke(lambda: panel.open_media_message(message))
        else:
            self._invoke(lambda: panel.activate_message(message))

    def open_file(self, entry=None):
        entry = entry or self._selected()
        panel = self.panel
        if entry is not None and panel is not None and can_open(entry.message):
            self._invoke(lambda: panel.open_media_message(entry.message))

    def save(self, entry=None):
        entry = entry or self._selected()
        panel = self.panel
        if entry is not None and panel is not None and not can_save(entry.message):
            self._nothing_to_save()
            return
        if entry is not None and panel is not None:
            # parent: a Save dialog owned by the main window, which this modal
            # window disabled, hands the activation back to a disabled window.
            self._invoke(lambda: panel.save_media_message(entry.message, parent=self._owner))

    def copy(self, entry=None):
        entry = entry or self._selected()
        panel = self.panel
        if entry is None or panel is None:
            return
        method = copy_method_for_message(entry.message)
        if method and hasattr(panel, method):
            self._invoke(lambda: getattr(panel, method)(entry.message))

    def show_in_folder(self, entry=None):
        entry = entry or self._selected()
        panel = self.panel
        if entry is not None and panel is not None and not can_save(entry.message):
            self._nothing_to_save()
        elif entry is not None and panel is not None:
            self._invoke(lambda: panel.show_message_in_folder(entry.message))

    def _nothing_to_save(self):
        """A key on a row with no file: say so, as the message list does."""
        self._mw.output(self._mw.i18n.t("save_as_nothing_to_save"), interrupt=True)

    # ── the conversation's commands ──────────────────────────────────────

    def _run(self, entry, action):
        """*action* on the open conversation's copy of the row, with the
        window open; then drop the row when the action removed the message or
        its star."""
        panel = self.panel
        if panel is None:
            return
        index = []
        self._invoke(lambda: index.append(panel._resident_message_index(entry.message)))
        # The window's keys act on its own rows, never on what the
        # conversation has selected.
        with selection_within(panel, [entry.message_id]) as outside:
            self._invoke(action)
        if outside:
            self._invoke(lambda: panel._refresh_message_rows_by_ids(sorted(outside)))
        records = ((panel.conversation or {}).get("messages", {}).get("messages", {})
                   .get("records", []))
        resident = not index or not isinstance(index[0], int) or index[0] >= 0
        if resident and gone_after_action(records, entry.message_id):
            self._drop(entry)

    def run_command(self, entry, command):
        """The message list's shortcut *command* on *entry*: in place when its
        chat is the open one, otherwise in the conversation."""
        panel = self.panel
        if panel is None:
            return
        if self.chat_open(entry):
            self._run(entry, lambda: panel.run_message_command(entry.message, command))
        else:
            self._leave(entry, lambda: panel.run_message_command(entry.message, command))

    def on_key(self, event) -> bool:
        """The key of the focused row; True when it was one of the actions.
        Called before the window's own Enter handling (its default button)."""
        entry = self._selected()
        if entry is None:
            return False
        if event.GetKeyCode() == wx.WXK_DELETE and not event.HasAnyModifiers():
            self._unstar()
            return True
        if self.panel is None:
            return False
        action = row_key(lambda shortcut_id: matches(self._owner, event, shortcut_id),
                         self.chat_open(entry))
        if action is None:
            return False
        kind, shortcut_id = action
        if kind == "activate":
            self.activate(entry)
        elif kind == "unstar":
            self._unstar()
        elif kind == "save":
            self.save(entry)
        elif kind == "copy":
            self.copy(entry)
        elif kind == "folder":
            self.show_in_folder(entry)
        elif kind == "leave":
            command = command_for(shortcut_id)
            panel = self.panel
            self._leave(entry, lambda: panel.run_message_command(entry.message, command))
        else:
            self.run_command(entry, command_for(shortcut_id))
        return True

    # ── the context menu ─────────────────────────────────────────────────

    def on_context_menu(self, event):
        entry = self._selected()
        panel = self.panel
        if entry is None or panel is None:
            return
        self._menu_entry = entry
        self._ids = {}
        menu = self._conversation_menu(entry) if self.chat_open(entry) else self._short_menu(entry)
        if menu is None:
            return
        self._item_ids = _item_ids(menu)
        try:
            self._list.PopupMenu(menu)
        finally:
            menu.Destroy()
            # Ids are recycled: a later menu of the window must not match.
            self._menu_entry, self._item_ids, self._ids = None, set(), {}

    def _conversation_menu(self, entry):
        """The message list's own menu for the row, led by "Open in the
        conversation" as in the pinned window. Its items bind on the panel, so
        a click is handed on (on_menu); only the star item is ours, since every
        row here is starred."""
        panel = self.panel
        i18n = self._mw.i18n
        # Built on the window's part of the selection, like the actions it
        # runs (_run): "Selected messages" only when this row is selected.
        with selection_within(panel, [entry.message_id]):
            menu = panel.message_context_menu_for(entry.message, leave=self._leave_menu)
        if menu is None:
            return None
        go = i18n.t("starred_open").replace("&", "")
        self._ids[menu.Prepend(wx.ID_ANY, f"{go}\tEnter").GetId()] = "go"
        menu.InsertSeparator(1)
        star = command_id(panel, command_for(UNSTAR))
        if star is not None:
            self._ids[star] = "unstar"
        return menu

    def _leave_menu(self, handler):
        """Wraps the items of the message list's menu that belong in the
        conversation (reply, edit, the quoted message...)."""
        return lambda event: self._leave(self._menu_entry, lambda: handler(event))

    def _short_menu(self, entry):
        """A row of a chat that is not open: the actions that read only the
        message, and the others through the conversation."""
        i18n = self._mw.i18n
        owner = self._owner
        menu = wx.Menu()
        message = entry.message

        def add(label, action, shortcut_id=None):
            if shortcut_id:
                label = popup_item_label(owner, label, shortcut_id)
            self._ids[menu.Append(wx.ID_ANY, label).GetId()] = action

        def in_conversation(shortcut_id):
            command = command_for(shortcut_id)
            return lambda e: self._leave(
                e, lambda: self.panel.run_message_command(e.message, command))

        go = i18n.t("starred_open").replace("&", "")
        self._ids[menu.Append(wx.ID_ANY, f"{go}\tEnter").GetId()] = "go"
        menu.AppendSeparator()
        if can_activate(message):
            add(i18n.t("starred_play_or_open"), self.activate, ACTIVATE)
        if can_open(message):
            add(i18n.t("starred_open_file"), self.open_file)
        if can_save(message):
            add(i18n.t("save_as"), self.save, "messages.ID_CTRL_SHIFT_S")
        copy_method = copy_method_for_message(message)
        if copy_method:
            add(i18n.t("copy_file" if copy_method == "_on_menu_copy_file" else "copy_message_text"),
                self.copy, "messages.ID_CTRL_C")
        menu.AppendSeparator()
        for label_key, shortcut_id in (("reply_message", "messages.ID_ALT_R"),
                                       ("forward_message", "messages.ID_CTRL_SHIFT_E"),
                                       ("react_to_message", "messages.ID_CTRL_SHIFT_R"),
                                       ("delete_message", "messages.ID_DELETE_MSG")):
            # Delete is this list's "Remove star": the menu item has no key.
            add(i18n.t(label_key), in_conversation(shortcut_id),
                None if label_key == "delete_message" else shortcut_id)
        menu.AppendSeparator()
        add(i18n.t("starred_unstar").replace("&", ""), lambda _e: self._unstar(), None)
        return menu

    def on_menu(self, event) -> bool:
        """EVT_MENU of the owner; True when the item belonged to the menu
        popped up here (the owner Skips the rest)."""
        entry = self._menu_entry
        ident = event.GetId()
        if entry is None or ident not in self._item_ids:
            return False
        target = self._ids.get(ident)
        if target == "go":
            self._leave(entry, None)
        elif target == "unstar":
            self._unstar()
        elif callable(target):
            target(entry)
        else:
            panel = self.panel
            self._run(entry, lambda: panel.forward_message_menu_event(
                entry.message, ident, event.GetInt()))
        return True


def _item_ids(menu):
    """The ids of every item of *menu*, submenus included."""
    ids = set()
    for item in menu.GetMenuItems():
        ids.add(item.GetId())
        submenu = item.GetSubMenu()
        if submenu is not None:
            ids |= _item_ids(submenu)
    return ids
