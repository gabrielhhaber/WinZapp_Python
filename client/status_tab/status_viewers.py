"""StatusViewersDialog: who viewed one of the account's own posted statuses,
and when — opened only from MyStatusDialog (status_tab/status_dialogs.py),
never from the media viewer that shows other people's statuses, since
neither engine has a viewer list for those.

Both engines answer the same GET .../status/:id/viewers shape
(client/core/status_viewers.py calls it through core.group_invitation's
connection_identity(), which already picks WPPConnect's or the Neonize
bridge's own server/port/token — see neonize_bridge/status_viewers.py for
that side).
"""

import logging
import threading
import wx

from core.group_invitation import connection_identity
from core.locale_format import preview_time_text
from core.participant_names import person_name
from core.status_viewers import get_status_viewers


def _format_viewer_rows(main_window, viewers: list) -> list:
    """[row text] for each viewer once, oldest first, never a raw JID. This
    account itself is no viewer. The order and both rules are kept here because
    WhatsApp Web's list promises none of them."""
    i18n = main_window.i18n
    seen = {}
    for entry in viewers or []:
        jid = (entry or {}).get("jid", "") if isinstance(entry, dict) else ""
        if not jid:
            continue
        if jid.endswith("@lid"):
            jid = (getattr(main_window, "_lid_to_phone", None) or {}).get(jid) or jid
        jid = main_window._normalize_jid(jid)
        if main_window._is_self_jid(jid):
            continue
        t = entry.get("t") or 0
        if jid not in seen or 0 < t < (seen[jid] or float("inf")):
            seen[jid] = t
    rows = []
    # A view whose time is not known goes last.
    for jid, t in sorted(seen.items(), key=lambda item: (not item[1], item[1])):
        name = person_name(main_window, jid)
        when = preview_time_text(t, i18n)
        rows.append(i18n.t("status_viewer_row").format(name=name, when=when) if when else name)
    return rows


class StatusViewersDialog(wx.Dialog):
    def __init__(self, parent, main_window, status_id: str):
        i18n = main_window.i18n
        super().__init__(
            parent,
            title=i18n.t("status_view_viewers"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._mw = main_window
        self._status_id = status_id
        self._is_closed = False
        self._init_ui()
        self._load_viewers()

    def _init_ui(self):
        i18n  = self._mw.i18n
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        self._list = wx.ListCtrl(panel, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self._list.InsertColumn(0, i18n.t("status_view_viewers"), width=300)
        sizer.Add(self._list, 1, wx.EXPAND | wx.ALL, 8)

        btn_sizer = wx.StdDialogButtonSizer()
        close_btn = wx.Button(panel, wx.ID_CANCEL, i18n.t("close"))
        close_btn.Bind(wx.EVT_BUTTON, self._on_close)
        btn_sizer.AddButton(close_btn)
        btn_sizer.Realize()
        sizer.Add(btn_sizer, 0, wx.ALIGN_CENTER | wx.ALL, 8)

        panel.SetSizer(sizer)
        sizer.Fit(panel)

        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetSize((400, 300))
        self.CenterOnScreen()
        self.Bind(wx.EVT_CLOSE, self._on_close)

    def _on_close(self, event):
        self._is_closed = True
        event.Skip()

    def _load_viewers(self):
        i18n = self._mw.i18n
        self._list.DeleteAllItems()
        self._list.Append((i18n.t("status_loading"),))

        connection = connection_identity(self._mw)
        status_id = self._status_id

        def work():
            try:
                viewers = get_status_viewers(connection, status_id)
                error = None
            except ValueError as exc:
                viewers, error = [], str(exc)
            wx.CallAfter(self._finish_load, viewers, error)

        threading.Thread(target=work, daemon=True, name="status_viewers-load_viewers").start()

    def _finish_load(self, viewers, error):
        if self._is_closed or not bool(self):
            return
        i18n = self._mw.i18n
        self._list.Freeze()
        try:
            self._list.DeleteAllItems()
            if error is not None:
                logging.warning("[status] viewers_failed code=%s", error)
                self._list.Append((i18n.t("status_viewers_unavailable"),))
            else:
                rows = _format_viewer_rows(self._mw, viewers)
                if not rows:
                    self._list.Append((i18n.t("status_no_viewers"),))
                else:
                    for row in rows:
                        self._list.Append((row,))
        finally:
            self._list.Thaw()
        if self._list.GetItemCount() > 0:
            self._list.Focus(0)
            self._list.Select(0)
