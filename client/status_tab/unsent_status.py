"""UnsentStatusMixin — part of StatusPanel (see status_tab/__init__.py).

A status post that failed, or that WinZapp could not confirm in time
(status_rules.STATUS_POST_UNCONFIRMED: it may have gone out), used to leave
nothing behind but a message box. It now stays in the Status list, right
after "My status", as one row per post, with a context menu and a key
(Ctrl+Shift+Y, configurable as status.ID_CTRL_SHIFT_Y) to try sending it
again, and the menu's Discard to drop it. Never sent again by itself: an
unconfirmed one may already be up, so trying again is the user's call.

The rows live in memory only (``_unsent_status_posts``): the file a media post
was made from is still on disk, but nothing about a failed post is worth
keeping across a restart.
"""

import os
import threading
import uuid

import wx
from core.menu_binds import releases_menu_binds

from ui.shortcut_bindings import refresh_popup_shortcuts

FAILED = "failed"
UNCONFIRMED = "unconfirmed"
TEXT = "text"
MEDIA = "media"


def unsent_post(kind, state, text="", path="", caption=""):
    """One unsent post, as the list keeps it."""
    return {"id": str(uuid.uuid4()), "kind": kind, "state": state,
            "text": text or "", "path": path or "", "caption": caption or ""}


def unsent_row_label(post, i18n) -> str:
    """"Status not sent: video clip.mp4, failed" — what, and how it ended.
    The text of a text status is not read out: it may be long, and the user
    wrote it a moment ago."""
    what = (os.path.basename(post["path"]) if post["kind"] == MEDIA
            else i18n.t("status_unsent_text"))
    state = i18n.t("status_unsent_unconfirmed" if post["state"] == UNCONFIRMED
                   else "status_unsent_failed")
    return i18n.t("status_unsent_row").format(what=what, state=state)


def can_retry(post, file_exists=os.path.isfile) -> bool:
    """A text always; a media post while its file is still there."""
    if post.get("kind") == TEXT:
        return bool(post.get("text"))
    return bool(post.get("path")) and file_exists(post["path"])


def restored_row(old_row, unsent_id, entry, row_unsent, contact_row, contacts, count):
    """The row to focus after the list was rebuilt: the same unsent post, or
    the same contact (found by its entry, or by its JID when the statuses were
    loaded again: the rebuild re-sorts them), else
    the old row number kept inside the list; -1 for an empty list."""
    if count <= 0:
        return -1
    if unsent_id is not None:
        for row, post_id in row_unsent.items():
            if post_id == unsent_id:
                return row
    if entry is not None:
        for index, candidate in enumerate(contacts):
            same = candidate is entry or (entry.get("jid") and candidate.get("jid") == entry["jid"])
            if same and index in contact_row:
                return contact_row[index]
    return min(max(old_row, 0), count - 1)


def status_id_at(entry, index):
    """The id of a contact's status by its position, or None."""
    statuses = (entry or {}).get("statuses") or []
    return (statuses[index].get("key") or {}).get("id") if 0 <= index < len(statuses) else None


def keep_chosen_contact(panel, row, status_id):
    """The rebuild forgot which contact, and which of their statuses, the like,
    reply and copy keys act on: the contact of the focused row, on the status
    with this id if it is still there."""
    index = panel._status_row_contact.get(row, -1)
    if not 0 <= index < len(panel._status_contacts):
        return
    panel._selected_contact_idx = index
    ids = [(s.get("key") or {}).get("id") for s in panel._status_contacts[index].get("statuses", [])]
    panel._current_status_idx = ids.index(status_id) if status_id in ids else 0


class UnsentStatusMixin:
    """The Status list's rows of posts not sent, and trying them again."""

    # ── Recorded by the post paths (status_composer.py), on the wx thread ──

    def _remember_unsent_status(self, post):
        posts = getattr(self, "_unsent_status_posts", None)
        if posts is None:
            posts = self._unsent_status_posts = []
        posts.append(post)
        self._redraw_unsent_rows()

    def _unsent_rows(self, i18n):
        """(label, id) of every unsent post, for StatusListMixin._populate_list()."""
        return [(unsent_row_label(post, i18n), post["id"])
                for post in getattr(self, "_unsent_status_posts", ())]

    def _unsent_post_at(self, row):
        post_id = getattr(self, "_status_row_unsent", {}).get(row)
        return next((post for post in getattr(self, "_unsent_status_posts", ())
                     if post["id"] == post_id), None)

    def _redraw_unsent_rows(self):
        """Rebuild the list with the rows as they are now, keeping the user on
        the same row by what it is (the rebuild inserts or removes unsent rows
        above it and re-sorts the contacts), inside Freeze/Thaw. Statuses that a
        quiet load left in `_waiting_statuses` come in with it.

        Not while a status is open in the inline viewer (the rebuild closes
        it, and showing it again restarts a video being watched) or in the
        media viewer (which goes back to its contact by position), nor while
        a status is being composed (the list is hidden then). The rows wait
        (`_unsent_redraw_pending`) until the viewer or the composer closes
        (`_flush_unsent_redraw()`) or the list is rebuilt anyway, which brings
        them in by itself.

        Putting the focus back selects the row, and in classic mode a
        selected contact opens the inline viewer: `_restoring_status_row`
        tells the selection handler this one is not the user's."""
        if getattr(self, "_list_is_loading", False) or not hasattr(self, "_status_contacts"):
            return
        composing = getattr(self, "_is_status_composer_open", None)
        if (self._viewer_panel.IsShown() or getattr(self, "_media_viewer_open", False)
                or (callable(composing) and composing())):
            self._unsent_redraw_pending = True
            return
        self._unsent_redraw_pending = False
        lst = self._status_list
        row = lst.GetFocusedItem()
        unsent_id = getattr(self, "_status_row_unsent", {}).get(row)
        contact_idx = getattr(self, "_status_row_contact", {}).get(row, -1)
        contacts = self._status_contacts
        entry = contacts[contact_idx] if 0 <= contact_idx < len(contacts) else None
        chosen = getattr(self, "_selected_contact_idx", -1) == contact_idx >= 0
        current = status_id_at(entry, getattr(self, "_current_status_idx", 0))
        my_statuses, contacts = (getattr(self, "_waiting_statuses", None)
                                 or (self._my_statuses, contacts))
        lst.Freeze()
        try:
            self._populate_list(my_statuses, contacts, focus_first=False)
            target = restored_row(row, unsent_id, entry, self._status_row_unsent,
                                  self._status_contact_row, self._status_contacts,
                                  lst.GetItemCount())
            if target >= 0:
                self._restoring_status_row = True
                try:
                    lst.Focus(target)
                    lst.Select(target)
                finally:
                    self._restoring_status_row = False
                if chosen:
                    keep_chosen_contact(self, target, current)
        finally:
            lst.Thaw()

    def _hide_status_viewer(self):
        """Hide the inline viewer. Every way of closing it goes through here,
        so the unsent rows that waited for it (see above) come in: after Esc,
        the usual way out, too."""
        self._viewer_panel.Hide()
        if getattr(self, "_unsent_redraw_pending", False):
            wx.CallAfter(self._flush_unsent_redraw)

    def _flush_unsent_redraw(self):
        """The rows that waited for the inline viewer to close (see above)."""
        if getattr(self, "_unsent_redraw_pending", False) and not self._viewer_panel.IsShown():
            self._redraw_unsent_rows()

    # ── The menu and the key ──────────────────────────────────────────────

    @releases_menu_binds
    def _on_status_list_context_menu(self, event):
        post = self._unsent_post_at(self._status_list.GetFocusedItem())
        if post is None:
            event.Skip()
            return
        i18n = self.main_window.i18n
        menu = wx.Menu()
        retry = menu.Append(wx.ID_ANY, f"{i18n.t('status_retry_post')}\tCtrl+Shift+Y")
        retry.Enable(can_retry(post))
        discard = menu.Append(wx.ID_ANY, i18n.t("status_discard_unsent"))
        self.Bind(wx.EVT_MENU, lambda e, p=post["id"]: self._retry_unsent_status(p), retry)
        self.Bind(wx.EVT_MENU, lambda e, p=post["id"]: self._discard_unsent_status(p), discard)
        refresh_popup_shortcuts(self, 'status', menu)
        self.PopupMenu(menu)
        menu.Destroy()

    def _on_accel_retry_status_post(self, event=None):
        post = self._unsent_post_at(self._status_list.GetFocusedItem())
        if post is None:
            self.main_window.output(self.main_window.i18n.t("status_retry_not_available"),
                                    interrupt=True)
            return
        self._retry_unsent_status(post["id"])

    # ── Trying again, discarding ──────────────────────────────────────────

    def _retry_unsent_status(self, post_id):
        post = next((p for p in getattr(self, "_unsent_status_posts", ()) if p["id"] == post_id), None)
        if post is None:
            return
        if not can_retry(post):
            self.main_window.output(self.main_window.i18n.t("status_retry_file_missing"),
                                    interrupt=True)
            return
        # One post at a time, the same guard as Post (status_composer.py).
        if not self._begin_status_post():
            return
        # Out of the list now: a new failure puts it back as a new row.
        self._unsent_status_posts.remove(post)
        self._redraw_unsent_rows()
        if post["kind"] == TEXT:
            target, args = self._send_text_status_bg, (post["text"],)
        else:
            target, args = self._send_all_media_statuses_bg, ([post["path"]], post["caption"])
        threading.Thread(target=target, args=args, daemon=True, name="unsent_status-retry_unsent_status").start()

    def _discard_unsent_status(self, post_id):
        posts = getattr(self, "_unsent_status_posts", [])
        self._unsent_status_posts = [p for p in posts if p["id"] != post_id]
        self._redraw_unsent_rows()
        self.main_window.output(self.main_window.i18n.t("status_unsent_discarded"), interrupt=True)
