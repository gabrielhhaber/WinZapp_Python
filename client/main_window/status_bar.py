"""The status bar at the bottom of the main window (issue #1162).

A plain ``wx.StatusBar`` with one field per item, so a screen reader reads it
on request (NVDA+End) without the keyboard focus moving. Nothing here speaks:
a change only repaints a field. Which items there are, their order and what
each says live in ``core/status_bar.py``; this module gathers the live values.
Values the app does not know are left out of the dict, never estimated.
"""

import ctypes
import ctypes.wintypes
import logging
import sys
import threading
import time

import wx

from core import status_bar as sb
from core.status_bar import count_failed_sends
from core.utils import effective_unread_count

_TICK_MS = 1000
#: Counts that need a pass over every chat are recomputed at most this often,
#: unless the chat list or the window title just changed.
_CHAT_SCAN_SECONDS = 3.0
_FAILED_SCAN_SECONDS = 20.0


def send_failures_changed(window):
    """The set of failed sends may have changed: count again now.

    Called when a row is marked not sent and when a failed row leaves (deleted,
    resent, its chat deleted or cleared). The count is taken by one background
    scan that never runs twice at once: events that arrive meanwhile only set
    `dirty`, so the next scan follows at the next tick. The periodic scan every
    _FAILED_SCAN_SECONDS stays as the fallback for the paths not hooked (a sync
    replacing a record)."""
    state = getattr(window, "_status_bar_failed", None)
    if state is None:
        return
    state["at"] = 0.0
    state["dirty"] = True          # a scan already running started before this failure
    repaint = getattr(window, "request_status_bar_repaint", None)
    if repaint is not None:
        repaint()


def window_restored(window):
    """The window came back from the tray: put the bar along the bottom edge
    (ShowWindow resized the frame behind wx's back) and bring its text up to
    date (the ticks were skipped while hidden)."""
    for name in ("queue_status_bar_placement", "refresh_status_bar"):
        action = getattr(window, name, None)
        if action is not None:
            action()


class StatusBarMixin:
    def install_status_bar(self):
        """Create the bar (hidden when the setting is off) and start its refresh tick."""
        self.status_bar_transfers = sb.TransferTracker()
        self._status_bar_fields = None
        self._status_bar_scan = {"at": 0.0, "unread_messages": 0, "unread_chats": 0,
                                 "chats": None}
        self._status_bar_failed = {"at": 0.0, "count": None, "running": False}
        self._status_bar_dirty = True
        self.status_bar = wx.StatusBar(self, name="WinZapp")
        self.SetStatusBar(self.status_bar)
        self._status_bar_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_status_bar_tick, self._status_bar_timer)
        for event in (wx.EVT_SIZE, wx.EVT_SHOW, wx.EVT_MAXIMIZE, wx.EVT_ACTIVATE):
            self.Bind(event, self._on_status_bar_geometry_event)
        self._status_bar_fix_queued = False
        self.apply_status_bar_settings()

    def _on_status_bar_geometry_event(self, event):
        event.Skip()
        self.queue_status_bar_placement()

    def queue_status_bar_placement(self):
        """Check the bar's place once the frame has finished its own layout
        (one check per burst of resizes, never from inside the size event)."""
        # Missing flag: install_status_bar() has not run yet, so nothing to place.
        if getattr(self, "_status_bar_fix_queued", True):
            return
        self._status_bar_fix_queued = True
        wx.CallAfter(self.keep_status_bar_at_bottom)

    def keep_status_bar_at_bottom(self):
        """Put the bar along the bottom edge when it is not there.

        wx lays the bar out only while the frame is on screen. A window that is
        hidden to the tray and brought back with ShowWindow, started
        maximized, or restored from minimized can be resized while the bar keeps
        its old rectangle, and NVDA+End then reads the row under the window's
        bottom-left corner (api.getStatusBar() asks for the object there)."""
        self._status_bar_fix_queued = False
        bar = getattr(self, "status_bar", None)
        if bar is None or not bar.IsShown() or sys.platform != "win32" or self.IsIconized():
            return
        try:
            rect = ctypes.wintypes.RECT()
            if not ctypes.windll.user32.GetClientRect(self.GetHandle(), ctypes.byref(rect)):
                return
            wanted = sb.bar_rect_at_bottom(rect.right, rect.bottom, bar.GetSize().height)
            if sb.is_misplaced(tuple(bar.GetRect()), wanted):
                bar.SetSize(*wanted)
                bar.Refresh()
        except Exception:
            logging.exception("[status_bar] could not place the bar")

    def apply_status_bar_settings(self):
        """Show or hide the bar and repaint it from the saved configuration."""
        bar = getattr(self, "status_bar", None)
        if bar is None:
            return
        enabled = sb.is_enabled(getattr(self, "settings", {}))
        self._status_bar_fields = None
        self._status_bar_dirty = True
        if enabled:
            bar.Show()
            if not self._status_bar_timer.IsRunning():
                self._status_bar_timer.Start(_TICK_MS)
            self._paint_status_bar()
        else:
            self._status_bar_timer.Stop()
            bar.Hide()
        self.SendSizeEvent()
        self.queue_status_bar_placement()

    def refresh_status_bar(self):
        """The chat list or the status changed: repaint on the next tick's work."""
        self._status_bar_dirty = True
        bar = getattr(self, "status_bar", None)
        if bar is not None and bar.IsShown():
            wx.CallAfter(self._paint_status_bar)

    def request_status_bar_repaint(self):
        """Something the bar shows changed that is not a chat count (a voice
        message started, paused or ended): repaint once, soon, however many
        times this is called before the repaint runs."""
        bar = getattr(self, "status_bar", None)
        if bar is None or not bar.IsShown() or getattr(self, "_status_bar_repaint_queued", False):
            return
        self._status_bar_repaint_queued = True
        wx.CallAfter(self._run_queued_status_bar_repaint)

    def _run_queued_status_bar_repaint(self):
        self._status_bar_repaint_queued = False
        self._paint_status_bar()

    def _on_status_bar_tick(self, event):
        # Hidden in the tray nobody can read the bar; restore_window() repaints
        # it, so the once-a-second rebuild is skipped meanwhile.
        if getattr(self, "_window_hidden", False):
            return
        self._paint_status_bar()

    def _paint_status_bar(self):
        bar = getattr(self, "status_bar", None)
        if bar is None or not bar.IsShown():
            return
        try:
            fields = sb.compose_fields(
                self.i18n, sb.items_of(self.settings), self._status_bar_values())
        except Exception:
            logging.exception("[status_bar] could not build the fields")
            return
        if fields == self._status_bar_fields:
            return
        self._status_bar_fields = fields
        count = max(1, len(fields))
        bar.SetFieldsCount(count)
        bar.SetStatusWidths([-1] * count)
        for index in range(count):
            bar.SetStatusText(fields[index] if index < len(fields) else "", index)

    # ── live values ────────────────────────────────────────────────────────

    def _status_bar_values(self) -> dict:
        values = {}
        if getattr(self, "offline_mode", False):
            values["connection"] = "offline_mode"
        else:
            values["connection"] = "online" if getattr(self, "_wa_connected", False) else "offline"
        values["syncing"] = bool(getattr(self, "_initial_sync_running", False))
        state = getattr(self, "_last_sync_state", None)
        if isinstance(state, dict) and state.get("completed_at"):
            values["last_sync"] = state["completed_at"]
        values["account"] = getattr(self, "account_name", "")
        status = getattr(self, "_tray_status", "")
        if status:
            values["background"] = status

        values.update(self._status_bar_chat_values())

        queue = getattr(self, "message_queue", None)
        if queue is not None:
            values["pending"] = queue.pending_count()
            uploads = queue.media_count()
        else:
            uploads = 0
        tracker = self.status_bar_transfers
        if not uploads:
            # The queue is the truth about uploads: with none in it, a fraction
            # left by one that failed or was cancelled is not a transfer.
            tracker.clear("upload")
        values["uploads"] = uploads
        values["downloads"] = tracker.download_count()
        fractions = tracker.upload_fractions() + tracker.download_fractions()
        if fractions:
            values["transfer_percent"] = int(100 * sum(fractions) / len(fractions))
        failed = self._status_bar_failed_count()
        if failed is not None:
            values["failed"] = failed

        panel = getattr(self, "conversations_panel", None)
        if panel is not None and panel.IsShown():
            try:
                values.update(panel.status_bar_context())
            except Exception:
                logging.exception("[status_bar] conversation context failed")
        return values

    def _status_bar_chat_values(self) -> dict:
        scan = self._status_bar_scan
        now = time.monotonic()
        if self._status_bar_dirty or now - scan["at"] >= _CHAT_SCAN_SECONDS:
            self._status_bar_dirty = False
            scan["at"] = now
            deleted = getattr(self, "_deleted_chats", ())
            messages = chats = 0
            for jid, chat in list(self.chats.items()):
                if jid in deleted or self.is_chat_locked(jid):
                    continue
                unread = effective_unread_count(chat)
                if unread > 0:
                    messages += unread
                    chats += 1
            scan["unread_messages"], scan["unread_chats"] = messages, chats
            total = 0
            for name in ("conversations_panel", "archived_conversations_panel"):
                listed = getattr(getattr(self, name, None), "_all_chats_list", None)
                if listed is None:
                    total = None
                    break
                total += len(listed)
            scan["chats"] = total
        values = {"unread_messages": scan["unread_messages"], "unread_chats": scan["unread_chats"]}
        if scan["chats"] is not None:
            values["chats"] = scan["chats"]
        return values

    def _status_bar_failed_count(self):
        """The failed-send count, scanned in the background (it reads every
        chat), or None before the first scan finishes."""
        state = self._status_bar_failed
        wanted = any(e["on"] and e["id"] == "failed" for e in sb.items_of(self.settings))
        if (wanted and not state["running"]
                and (state.get("dirty") or time.monotonic() - state["at"] >= _FAILED_SCAN_SECONDS)):
            state["running"] = True
            state["dirty"] = False

            def scan():
                try:
                    state["count"] = count_failed_sends(self.chats)
                except Exception:
                    logging.exception("[status_bar] failed-send scan")
                finally:
                    # A failure marked while this scan ran may not be in its count:
                    # scan again at the next tick instead of waiting the interval.
                    state["at"] = 0.0 if state.get("dirty") else time.monotonic()
                    state["running"] = False
                    repaint = getattr(self, "request_status_bar_repaint", None)
                    if repaint is not None:
                        wx.CallAfter(repaint)

            threading.Thread(target=scan, daemon=True, name="winzapp-status-bar-scan").start()
        return state["count"]
