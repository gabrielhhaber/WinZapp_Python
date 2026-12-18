from ui.shortcut_bindings import set_shortcut_label
import os
import sys
import wx

from core.button_visibility import SCREENS, hidden_buttons
from core.conversation_view import ARCHIVED, MAIN
from traceback import format_exc
from core.sound_system import SoundSystem
from ui.conversations import ConversationsPanel
from ui.shortcut_bindings import command_key_event, navigation_shortcut_label


def _hidden_navigation_items(main_window):
    hidden = hidden_buttons(getattr(main_window, "settings", {}))
    return {key.partition(".")[2] for key in hidden if key.startswith("navigation.")}


class NavigationPanel(wx.Panel):
    def __init__(self, main_window, parent):
        super().__init__(parent)

        self.main_window = main_window
        self.parent = parent

        self.init_UI()

    def init_UI(self):
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.nav_label = wx.StaticText(self, label=self.main_window.i18n.t("main_nav"))
        sizer.Add(self.nav_label, 0, wx.LEFT | wx.TOP, 5)

        self.nav_list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.nav_list.InsertColumn(0, self.main_window.i18n.t("main_nav"), width=180)

        self._nav_keys = []
        self.rebuild_items()

        self.nav_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_nav_item_selected)
        self.nav_list.Bind(wx.EVT_KEY_DOWN, self._on_nav_key_down)
        self.nav_list.Focus(0)
        self.nav_list.Select(0)
        sizer.Add(self.nav_list, 1, wx.EXPAND | wx.ALL, 5)

        self.SetSizer(sizer)

    def refresh_labels(self):
        """Update all translatable labels after a language change."""
        i18n = self.main_window.i18n
        set_shortcut_label(self, self.nav_label, 'main.ID_ALT_NAV', i18n.t("main_nav"))
        col = wx.ListItem()
        col.SetText(i18n.t("main_nav"))
        self.nav_list.SetColumn(0, col)
        self.rebuild_items()

    def rebuild_items(self):
        """Rebuild the small nav list when the vault or visibility settings change."""
        previous_key = None
        focused = self.nav_list.GetFocusedItem()
        if 0 <= focused < len(getattr(self, "_nav_keys", [])):
            previous_key = self._nav_keys[focused]

        self._hidden_navigation = _hidden_navigation_items(self.main_window)
        show_locked = getattr(self.main_window, "chat_lock_navigation_visible", lambda: False)()
        i18n = self.main_window.i18n
        labels = {"conversations": f"{i18n.t('conversations')} alt+1"}
        for key, label in SCREENS["navigation"][1].items():
            if key in self._hidden_navigation or (key == "locked" and not show_locked):
                continue
            labels[key] = i18n.t(label)
        labels["settings"] = f"{i18n.t('settings')} {i18n.t('settings_shortcut')}"
        keys = list(labels)
        labels = {key: navigation_shortcut_label(self.main_window, key, label)
                  for key, label in labels.items()}
        self.nav_list.Freeze()
        try:
            self.nav_list.DeleteAllItems()
            for key in keys:
                self.nav_list.Append((labels[key],))
        finally:
            self.nav_list.Thaw()
        self._nav_keys = keys
        self.refresh_archived_label()
        target = keys.index(previous_key) if previous_key in keys else 0
        if keys:
            self.nav_list.Focus(target)
            self.nav_list.Select(target)

    def refresh_visibility(self):
        if self._hidden_navigation != _hidden_navigation_items(self.main_window):
            self.rebuild_items()

    def refresh_archived_label(self):
        """Update the "Conversas arquivadas" nav item to reflect how many
        archived conversations currently have unread messages.

        Archived chats are deliberately excluded from the window-title
        unread count (see MainWindow._update_title()) — this is where that
        count surfaces instead, so it is not simply hidden information.
        """
        if "archived" not in getattr(self, "_nav_keys", []):
            return
        i18n = self.main_window.i18n
        count = self.main_window.get_archived_unread_count()
        if count <= 0:
            label = i18n.t("archived_chats_nav")
        elif count == 1:
            label = i18n.t("archived_chats_nav_unread_singular")
        else:
            label = i18n.t("archived_chats_nav_unread_plural").format(count=count)
        label = navigation_shortcut_label(self.main_window, 'archived', label)
        index = self._nav_keys.index("archived")
        if self.nav_list.GetItemText(index) != label:
            self.nav_list.SetItemText(index, label)

    def _on_nav_key_down(self, event):
        event = command_key_event(self, 'navigation', event)
        if event.GetKeyCode() == wx.WXK_SPACE:
            idx = self.nav_list.GetFocusedItem()
            if idx >= 0:
                self.nav_list.Select(idx)
                class _E:
                    def GetIndex(self): return idx
                self.on_nav_item_selected(_E())
        else:
            event.Skip()

    def on_nav_item_selected(self, event):
        index = event.GetIndex()
        mw = self.main_window
        if index < 0 or index >= len(self._nav_keys):
            return
        key = self._nav_keys[index]

        if key == "settings":
            mw.open_settings()
            return

        if key == "locked":
            mw.show_locked_chats_panel()
            return

        if key == "contacts":
            # a panel, as Communities (main_window/content_panels.py)
            from main_window.content_panels import show_contacts
            show_contacts(mw)
            return

        if key == "communities":
            # a panel, the same switch as Alt+8 (main_window/content_panels.py)
            from main_window.content_panels import show_communities
            show_communities(mw)
            return

        if key == "channels":
            from main_window.content_panels import show_channels
            show_channels(mw)
            return

        if key == "starred":
            from ui.dialogs.starred_messages import show_starred_messages
            show_starred_messages(mw, mw)
            return

        lock_vault = getattr(mw, "lock_chat_vault", None)
        if lock_vault is not None:
            lock_vault(silent=True, show_conversations=False)

        # Read before the panels are hidden: choosing the chat panel that is
        # already on screen switches nothing, so its open conversation stays.
        staying = mw.conversations_panel._detail_on_screen()

        # Hide all content panels, show the right one
        mw.conversations_panel.Hide()
        if hasattr(mw, "archived_conversations_panel"):
            mw.archived_conversations_panel.Hide()
        if hasattr(mw, "locked_conversations_panel"):
            mw.locked_conversations_panel.Hide()
        from main_window.content_panels import hide_side_panels
        hide_side_panels(mw)

        if key == "conversations":
            # Brings the chat list back (an archived chat's detail pane hid
            # it) and hides any conversation that belongs to another panel.
            mw.conversations_panel.show_chat_panel(MAIN, focus=False, keep=staying)
            mw.conversations_panel.conversations_list.SetFocus()
            if (mw.conversations_panel.conversations_list.GetFocusedItem() != -1
                    and mw.conversations_panel.conversations_list.GetItemCount() > 0):
                mw.output(
                    mw.conversations_panel.conversations_list.GetItemText(
                        mw.conversations_panel.conversations_list.GetFocusedItem()
                    ),
                    interrupt=True,
                )
        elif key == "archived" and hasattr(mw, "archived_conversations_panel"):
            mw.conversations_panel.show_chat_panel(ARCHIVED, keep=staying)
        elif key == "status" and hasattr(mw, "status_panel"):
            mw.status_panel.Show()
            mw.content_panel.Layout()
            mw.status_panel._add_status_btn.SetFocus()
            mw.status_panel.on_show()
        elif key == "calls" and hasattr(mw, "calls_panel"):
            mw.calls_panel.Show()
            mw.content_panel.Layout()
            mw.calls_panel.on_show()
