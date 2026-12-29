"""WindowLifecycleMixin — part of MainWindow (see main_window/__init__.py).

Moved verbatim out of main.py. Methods run with ``self`` bound to the
MainWindow instance, so every attribute set in MainWindow.__init__ is
available here.
"""

from main_window.status_bar import window_restored
import ctypes
import logging
import os
import sys
import threading
import time
import wx
from main_window.chats_store import (
    EARLY_FLUSH_QUEUE_WAIT_SECONDS, FLUSH_QUEUE_WAIT_SECONDS, FLUSH_ROUND_WAIT_SECONDS,
    SESSION_END_ROUND_WAIT_SECONDS)
from main_window.typing_feedback import stop_typing_sound
from main_window.close_action import (
    ask_close_action, close_decision, confirm_exit_with_unsent, resolve_close_action)
from core.api_client import api_post
from core.away_mode import away_enabled, away_from_computer, away_minutes, stay_online_enabled
from core.system_idle import system_idle_seconds
from core.online_presence_diagnostics import PresenceDiagnostics, diagnostic_headers, record_write
from main_window.presence_visibility import refresh_missing_presence
from main_window.exit_silence import exit_step, exit_phase, silence_for_exit


def clear_open_conversation_toast(window) -> None:
    """Take the open conversation's toast out of the notification area.

    A message that arrives while the window is in the background, in the chat
    that is already open, shows a toast; coming back to the window never opens
    that chat again, so nothing removed it (issue #921). Only the banner goes:
    nothing is marked as read here.
    """
    try:
        from core.conversation_view import conversation_in_view
        panel = getattr(window, "conversations_panel", None)
        manager = getattr(window, "notification_manager", None)
        if manager is None or not conversation_in_view(panel):
            return
        jid = (panel.conversation or {}).get("remoteJid", "")
        if jid:
            manager.clear_for_chat(jid, force=True)
    except Exception:
        logging.exception("[notify] clearing the open chat's toast failed")


_once_lock = threading.Lock()


def first_time(window, flag: str) -> bool:
    """True the first time it is asked for *flag* on *window*, False after.

    An exit can be reached twice (the close button and the tray, an update's
    quit and the user's): the second must not arm another deadline, start
    another teardown thread or remove the account a second time, nor let its
    thread end the process while the first is still deleting files."""
    with _once_lock:
        if vars(window).get(flag):      # not getattr: a Mock answers every name
            return False
        setattr(window, flag, True)
        return True


def _arm_hard_exit(seconds: float, reason: str, audit=None) -> threading.Timer:
    """os._exit(0) after `seconds`, whatever else is stuck by then.

    `audit` is the shutdown-audit writer: shutdown_audit.log is the only log
    that survives the next launch, and that next launch is where a report of a
    forced exit gets read.
    """
    def _fire():
        line = f"[shutdown] {reason} within {seconds:.0f}s — forcing the process to exit."
        try:
            logging.error(line)
        except Exception:
            pass
        if audit is not None:
            try:
                audit(line)
            except Exception:
                pass
        os._exit(0)

    timer = threading.Timer(seconds, _fire)
    timer.daemon = True
    timer.start()
    return timer


def save_drafts_before_exit(window) -> None:
    """The text typed and not sent, before the process ends. Never raises."""
    save = getattr(getattr(window, "conversations_panel", None), "flush_message_drafts", None)
    if callable(save):
        try:
            save()
        except Exception as exc:
            logging.warning("[shutdown] saving drafts failed: %s", type(exc).__name__)


#: How long the teardown waits for the UI thread to run a wx step.
TEARDOWN_UI_STEP_SECONDS = 5.0


def run_teardown_step_on_ui_thread(step, timeout=None):
    """Run *step* (wx timers, dialogs, the tray icon) on the UI thread.

    _perform_shutdown() runs on the winzapp-shutdown thread (and the IPC quit
    thread), and those steps called wx from there: wx objects belong to the
    thread that runs the main loop. The loop still pumps during the teardown
    (that is why it runs on a thread), so the step is handed to it and waited
    for, at most TEARDOWN_UI_STEP_SECONDS: a loop that no longer answers must
    not hold the exit. Called on the UI thread (WM_ENDSESSION), it runs at once.
    """
    if wx.IsMainThread():
        step()
        return
    done = threading.Event()

    def _run():
        try:
            step()
        except Exception:
            logging.exception("[shutdown] UI step failed")
        finally:
            done.set()

    try:
        wx.CallAfter(_run)
    except Exception:
        # No main loop left to hand it to: as before, from this thread.
        _run()
        return
    limit = TEARDOWN_UI_STEP_SECONDS if timeout is None else timeout
    if not done.wait(limit):
        logging.warning("[shutdown] the UI thread did not run a teardown step "
                        "within %.0f s; going on without it", limit)


class WindowLifecycleMixin:
    """Window activation, presence heartbeat, tray, close/hide/restore, focus and
    the shutdown path.
    """

    # ── Tray / window lifecycle ───────────────────────────────────────────────

    # ── Online presence ───────────────────────────────────────────────────────

    def _on_window_activate(self, event):
        """
        Fired by wxPython when the main window gains or loses OS focus.
        - Gained focus  → request "available"
        - Lost focus    → request "unavailable"

        Debounced: internal modal dialogs (pairing, settings, etc.) can toggle
        the main frame's activation state several times within milliseconds
        as focus moves to/from them, and each toggle used to fire its own
        presence POST. Only the state that's still current after a short
        quiet window gets sent, collapsing that flicker into a single request.
        """
        # Not debounced and deliberately ahead of every early return below:
        # holding a system-global hotkey is only acceptable while this window
        # really is the active one (see _set_bookmark_zero_hotkey).
        active = bool(event.GetActive())
        # Read by _window_can_ask() from the poll thread, which cannot ask wx.
        self._main_window_active = active
        self._set_bookmark_zero_hotkey(active)
        if active:
            # A key changed in another account answers here from the moment
            # this window comes forward, not from its next save.
            self._pull_shared_shortcuts()
            # The chat keys were used from another program (issue #1214):
            # open the chosen chat now, not after the presence debounce, or
            # NVDA reads the chat list wx restores focus to and then jumps.
            # CallAfter so it runs after wx's own focus restore.
            open_chosen = getattr(self, "_virtual_buffer_open_on_activation", None)
            if open_chosen is not None:
                wx.CallAfter(open_chosen)
        # A language another account chose while this window was the active
        # one waited for this: switching it with focus here would have NVDA
        # read the focused control again (_apply_pending_language_switch()).
        if not active:
            self._retry_pending_language_switch()
        if active:
            # Disabling the popup means "do not interrupt what I am doing",
            # not "hide the call controls". Once the user deliberately comes
            # back with Alt+Tab, put keyboard and screen-reader focus directly
            # on the in-window Desligar button — but only for a call that is
            # still RINGING (the bar lives inside this window, so this only
            # ever moves focus within the window already being activated).
            #
            # Deliberately NOT done for a call already answered: that call
            # lives in its own top-level window (voice_call_window)
            # precisely so the user can move freely between it and the
            # conversation list. An earlier version of this branch treated
            # the two cases the same and stole focus into voice_call_window
            # every time MainWindow itself became active — so switching to
            # WinZapp to read a conversation while on a call immediately
            # bounced focus (and, since SetFocus on another top-level window
            # also raises it on Windows, the window itself) back onto the
            # call window. Reported live: "ao mover para a janela do
            # WinZapp, sempre cai na janela ligação de voz". See
            # voice_call_window's own construction comment for the other
            # half of that fix (it is no longer owned by this window either).
            answer_button = getattr(self, "incoming_call_answer_button", None)
            call_bar = getattr(self, "incoming_call_bar", None)
            if answer_button is not None and call_bar is not None and call_bar.IsShown():
                wx.CallAfter(answer_button.SetFocus)
        if self.background_mode:
            event.Skip()
            return
        token = getattr(self, "token", None)
        if not token:
            event.Skip()
            return
        if self._presence_debounce_timer is not None and self._presence_debounce_timer.IsRunning():
            self._presence_debounce_timer.Stop()
        self._presence_debounce_timer = wx.CallLater(300, self._apply_window_activate, active)
        event.Skip()

    def _apply_window_activate(self, active: bool):
        """Actually send the presence update after `_on_window_activate`'s debounce settles."""
        if active:
            self._last_activation_time = time.time()
            clear_open_conversation_toast(self)
            getattr(self, "_away_interaction", lambda: None)()  # coming back to the window is being present
            # The Accounts menu is built once at startup from a registry
            # snapshot and shows only 'paired' accounts. If another account's
            # process paired / changed state after this menu was built (or its
            # process was still coming up), this window's menu goes stale and an
            # account "disappears" from it until 'Switch account' is opened.
            # Rebuilding on focus-gain keeps the menu (and the Ctrl+Alt+1..9
            # hotkey slot map, rebuilt inside _build_menubar) in sync with the
            # live registry — this is the moment the user returns to the window.
            self._refresh_accounts_menu_if_stale()
        self._sync_online_presence()

        if active:
            refresh_missing_presence(self)

    def _on_presence_timer(self, event):
        """Recheck the window, including while hidden, to retry failed writes."""
        self._sync_online_presence()

    def _sync_online_presence(self):
        """Read wx state only on the UI thread; one worker orders the writes."""
        if not hasattr(self, "_presence_timer"):
            return  # A connection callback can precede init_UI().
        if not hasattr(self, "_online_presence_sender"):
            from core.online_presence import OnlinePresenceSender
            self._online_presence_sender = OnlinePresenceSender(self._send_presence)
        connected = (bool(getattr(self, "token", None))
                     and getattr(self, "_wa_connected", False)
                     and not getattr(self, "_shutting_down", False))
        if not hasattr(self, "_online_presence_diagnostics"):
            self._online_presence_diagnostics = PresenceDiagnostics()
        inspect_window = (connected and not getattr(self, "background_mode", False)
                          and not getattr(self, "_window_hidden", False))
        ui_settings = (getattr(self, "settings", None) or {}).get("user_interface", {})
        stay_online = stay_online_enabled(ui_settings)
        away = getattr(self, "is_user_away", lambda: False)()
        if stay_online:
            away = away_from_computer(
                enabled=away_enabled(ui_settings), minutes=away_minutes(ui_settings),
                busy=self._away_busy() if hasattr(self, "_away_busy") else False,
                idle_seconds=system_idle_seconds(), winzapp_away=away,
            )
        decision = self._online_presence_diagnostics.decide(
            connected=bool(connected), token=bool(getattr(self, "token", None)),
            shutdown=bool(getattr(self, "_shutting_down", False)),
            background=bool(getattr(self, "background_mode", False)),
            hidden=bool(getattr(self, "_window_hidden", False)),
            shown=bool(self.IsShown()) if inspect_window else None,
            iconized=bool(self.IsIconized()) if inspect_window else None,
            active=bool(self.IsActive()) if inspect_window else None,
            away=away, stay_online=stay_online,
        )
        if not connected:
            self._presence_timer.Stop()
            self._online_presence_sender.submit(None)
            return
        self._online_presence_sender.submit(
            "available" if decision.online else "unavailable", diagnostic=decision)
        # Offline writes need retries too, and a reconnect needs an initial
        # write even if the window never gains/loses focus (background start).
        if not self._presence_timer.IsRunning():
            self._presence_timer.Start(20_000)

    def _send_presence(self, presence: str, *, diagnostic=None):
        """
        POST /api/{session}/set-online-presence
        Body: {"isOnline": true | false}

        Always runs on a background thread — never blocks the UI.
        """
        token = getattr(self, "token", None)
        if not token:
            record_write(diagnostic, skipped=True)
            return
        if (not getattr(self, "_wa_connected", False)
                or getattr(self, "_shutting_down", False)):
            logging.debug(
                "[presence] skipping '%s' — no live WhatsApp connection", presence
            )
            record_write(diagnostic, skipped=True)
            return
        url = f"{self.wpp_server}:{self.wpp_port}/api/{token}/set-online-presence"
        is_online = presence == "available"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            **diagnostic_headers(diagnostic),
        }
        started = time.monotonic()
        try:
            resp = api_post(
                url, json={"isOnline": is_online}, headers=headers, timeout=5
            )
            status = getattr(resp, "status_code", None)
            record_write(diagnostic, response=resp, elapsed=time.monotonic() - started)
            if status is not None and status >= 400:
                logging.warning(
                    "[presence] set-online-presence('%s') returned HTTP %s",
                    presence, status,
                )
        except Exception:
            record_write(diagnostic, failure=True, elapsed=time.monotonic() - started)
            logging.debug(
                "[presence] set-online-presence('%s') failed", presence, exc_info=True
            )

    def _init_tray(self):
        """Create the system-tray icon if the setting is enabled."""
        show = self.settings.get("general", {}).get("show_tray_icon", True)
        if show:
            from core.tray_manager import TrayIcon
            self.tray_icon = TrayIcon(self)

    def _sync_tray_icon_with_setting(self):
        """Put the tray icon in line with show_tray_icon when the setting
        changed without this window being asked: another account chose it
        (_apply_pulled_global_settings()).

        Turning it on is always safe. Turning it off is deferred while the
        window is hidden -- to the tray, by an account switch, or never shown
        (--background): without the icon only the global hotkey or another
        account's switch could bring it back, and the user who unticked the
        box in another window never chose that for this one. restore_window()
        calls this again, so it takes effect the moment the window is back.
        Neither direction moves focus or says anything.
        """
        show = self.settings.get("general", {}).get("show_tray_icon", True)
        # getattr: a pull can land before init_UI() has set the attribute.
        tray_icon = getattr(self, "tray_icon", None)
        if show and tray_icon is None:
            self._init_tray()
        elif not show and tray_icon is not None:
            if getattr(self, "_window_hidden", False) or getattr(self, "background_mode", False):
                return
            try:
                tray_icon.RemoveIcon()
                tray_icon.Destroy()
            except Exception:
                logging.exception("[tray] removing the icon failed")
            self.tray_icon = None

    def _on_close(self, event):
        """
        Intercept the window-close button.
        What happens follows the close_action setting (close_action.py):
        hide to the tray (the default), exit, or ask. Without a tray icon the
        window always exits.

        Uses Win32 ShowWindow(SW_HIDE) directly so that the window is
        physically hidden even when wx's internal IsShown() state has drifted
        out of sync (e.g. after another process showed the window via Win32
        without going through wx's Show() path).
        """
        decision = close_decision(
            resolve_close_action(self.settings.get("general", {})),
            self.tray_icon is not None)
        if decision == "ask":
            decision = ask_close_action(self) if event.CanVeto() else "exit"
            if decision == "cancel":
                event.Veto()
                return
        # Before anything below changes state (the vault locks, AI media
        # closes): a veto must leave the window exactly as it was. A close that
        # cannot be vetoed is the system's and is never asked about.
        if decision == "exit" and event.CanVeto() and not confirm_exit_with_unsent(self):
            event.Veto()
            return
        self._remember_focus_before_hide()
        stop_typing_sound(self)
        self.lock_chat_vault(silent=True, show_conversations=False)
        cp = getattr(self, "conversations_panel", None)
        if cp is not None and hasattr(cp, "close_ai_media"):
            cp.close_ai_media()
        if decision == "hide":
            try:
                import ctypes
                ctypes.windll.user32.ShowWindow(self.GetHandle(), 0)  # SW_HIDE = 0
            except Exception:
                self.Hide()
            self._window_hidden = True
            self._sync_online_presence()
            # One authoritative tray update now that the window is hidden.
            self.tray_icon.update_tooltip()
            event.Veto()
        else:
            self.real_exit()

    def _on_iconize(self, event):
        if event.IsIconized():
            stop_typing_sound(self)
            self.lock_chat_vault(silent=True, show_conversations=False)
        event.Skip()

    def hide_to_tray(self):
        """Hide this window to the tray WITHOUT quitting (the process keeps
        running so it still receives this account's messages/notifications).

        Used by the account switch (Option 2 UX): switching to another account
        brings that account's window forward and hides this one, so the user
        sees a single active window while every account stays live in the
        background. Mirrors _on_close's SW_HIDE path (bypasses wx state-drift).
        """
        if getattr(self, "tray_icon", None) is None:
            return
        self._remember_focus_before_hide()
        stop_typing_sound(self)
        self.lock_chat_vault(silent=True, show_conversations=False)
        cp = getattr(self, "conversations_panel", None)
        if cp is not None and hasattr(cp, "close_ai_media"):
            cp.close_ai_media()
        try:
            import ctypes
            ctypes.windll.user32.ShowWindow(self.GetHandle(), 0)  # SW_HIDE
        except Exception:
            self.Hide()
        self._window_hidden = True
        self._sync_online_presence()
        try:
            self.tray_icon.update_tooltip()
        except Exception:
            pass

    @staticmethod
    def _hotkey_hides_window(has_tray: bool, window_hwnd, foreground_hwnd) -> bool:
        """Whether the global hotkey should send the window to the tray.

        Only when this very window is the one in front (issue #258): a window
        that is hidden, minimised or merely behind another program is brought
        forward, as the hotkey always did. A WinZapp dialog in front does not
        count -- hiding the frame under it would strand the dialog. Without a
        tray icon nothing could bring the window back but the hotkey itself,
        so it is never hidden then (hide_to_tray() refuses for that reason).
        """
        return bool(has_tray and window_hwnd and foreground_hwnd == window_hwnd)

    def toggle_window_from_hotkey(self):
        """Global hotkey: open WinZapp, or hide it to the tray when it is in front."""
        try:
            foreground = ctypes.windll.user32.GetForegroundWindow()
        except Exception:
            foreground = None
        if WindowLifecycleMixin._hotkey_hides_window(
                getattr(self, "tray_icon", None) is not None, self.GetHandle(), foreground):
            logging.info("[hotkey] window in front — hiding to the tray")
            self.hide_to_tray()
            return
        self.restore_window(from_global_shortcut=True)

    def restore_window(self, from_global_shortcut=False):
        """Bring the WinZapp window to the foreground.

        Not once an exit was confirmed: the instance is going away, and a
        window shown now would flash back (or hand a second launch over to
        a process that is about to end).

        Uses Win32 ShowWindow + SetForegroundWindow directly to avoid wx
        state-drift: _on_close hides the window via SW_HIDE which bypasses
        wx's internal visibility tracking, so wx-level Show()/Raise() calls
        may silently no-op. SW_SHOWMAXIMIZED both un-hides/un-minimizes the
        window and (unlike SW_RESTORE, which reopens at whatever size it had
        before being hidden) always brings it back maximized — the size the
        app is meant to run at, and the one restore-from-tray is expected to
        return to.
        Also refreshes the chat list in case sync updates happened while the
        window was hidden.
        """
        if getattr(self, "_exit_requested", False):
            return
        import ctypes
        # The unread tally can have changed while hidden (read on the phone,
        # synced in the background) through a path that never refreshed the
        # title; recompute it before the window shows, so the screen reader
        # announces the right title on focus and never a stale "(1)".
        update_title = getattr(self, "_update_title", None)
        if callable(update_title):
            try:
                update_title()
            except Exception:
                logging.exception("[title] refreshing on restore failed")
        hwnd = self.GetHandle()
        SW_SHOWMAXIMIZED = 3
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED)
        # SetForegroundWindow() alone silently fails when another application
        # holds the foreground lock (Win32 foreground-stealing prevention). When
        # that happened the window stayed hidden/behind and the global hotkey
        # appeared "dead" until the app was restarted. Briefly attaching our
        # input queue to the current foreground thread lifts the lock so the
        # restore is reliable.
        try:
            kernel32 = ctypes.windll.kernel32
            fg_hwnd = user32.GetForegroundWindow()
            fg_thread = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
            cur_thread = kernel32.GetCurrentThreadId()
            attached = False
            if fg_thread and fg_thread != cur_thread:
                attached = bool(user32.AttachThreadInput(fg_thread, cur_thread, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
            if attached:
                user32.AttachThreadInput(fg_thread, cur_thread, False)
        except Exception:
            user32.SetForegroundWindow(hwnd)
        self._window_hidden = False
        window_restored(self)     # bar back at the bottom edge and up to date
        # When started via --background the window was never shown; clear the
        # flag so _allow_ui_focus_changes(), _on_window_activate() and the
        # notification window_active check all work correctly from now on.
        self.background_mode = False
        # ShowWindow via Win32 does NOT update wx's internal m_isShown flag, so
        # IsShown() returns False even though the window is physically visible.
        # Calling Show(True) syncs the flag without causing flicker (the window
        # is already visible to Win32 so SW_SHOW is a no-op at the OS level).
        if not self.IsShown():
            self.Show(True)
        # Native activation can arrive before the hidden/background flags
        # above are cleared; apply the restored state without waiting a tick.
        wx.CallAfter(self._sync_online_presence)
        # A tray icon another account turned off while this window was hidden
        # was kept for exactly this moment (_sync_tray_icon_with_setting()).
        try:
            self._sync_tray_icon_with_setting()
        except Exception:
            logging.exception("[tray] syncing the icon on restore failed")
        if hasattr(self, "conversations_panel"):
            wx.CallAfter(self.add_chats_to_ui)
        # A modal dialog open (an update prompt waiting while the window was in
        # the tray) disables this window: it, not the list, gets the front.
        from core.dialog_foreground import bring_modal_to_front, open_modal_dialog
        modal = open_modal_dialog(wx.GetTopLevelWindows())
        if modal is not None:
            wx.CallAfter(bring_modal_to_front, modal)
            return
        # Put keyboard focus on a real navigable control. After a
        # hide/restore (and especially repeated account switches) the frame can
        # come forward with focus sitting on the bare window, so arrow-key
        # navigation has nothing to act on until the user Tabs into a control.
        # Land focus on the open chat (focus setting) or the panel's list.
        # A chat the virtual buffer's chat keys chose is opened, and focused,
        # by the activation hook; checked here because that queued open clears
        # the choice before any CallAfter of ours could see it.
        if getattr(self, "_virtual_buffer_return_jid", None):
            return
        wx.CallAfter(self._focus_after_restore, from_global_shortcut)

    def _remember_focus_before_hide(self):
        """The control that has focus as the window goes to the tray, for the
        global shortcut's "last focused control" restore."""
        from core.tray_restore_focus import focus_owner
        try:
            self._focus_before_hide = focus_owner(wx.Window.FindFocus())
        except Exception:
            self._focus_before_hide = None

    def _focus_last_control(self):
        """Give focus back to the control remembered when the window was
        hidden; False when it is gone or not on screen."""
        control = getattr(self, "_focus_before_hide", None)
        self._focus_before_hide = None
        try:
            if control is None or not control.IsShownOnScreen() or not control.IsEnabled():
                return False
            control.SetFocus()
            return True
        except Exception:  # a destroyed wx object raises RuntimeError
            return False

    def _focus_after_restore(self, from_global_shortcut=False):
        """Where a restore from the tray puts focus. By the global shortcut,
        Settings > Interface decides: the control focused before hiding, or
        always the list of chats (core/tray_restore_focus.py). Otherwise a chat
        open on screen gets the "focus on open" setting, as choosing it in the
        list does; else the panel's own list."""
        from core import tray_restore_focus
        settings = getattr(self, "settings", None)
        if tray_restore_focus.wants_chat_list(settings, from_global_shortcut):
            self._focus_primary_control()
            return
        if (tray_restore_focus.wants_last_focused(settings, from_global_shortcut)
                and self._focus_last_control()):
            return
        panel = getattr(self, "conversations_panel", None)
        try:
            chat_on_screen = (panel is not None and panel.conversation is not None
                              and panel.conversation_panel.IsShownOnScreen())
        except Exception:
            chat_on_screen = False
        if chat_on_screen:
            panel._focus_already_open_conversation()
            return
        self._focus_primary_control()

    def _focus_primary_control(self):
        """Move keyboard focus to the primary navigable list of whichever
        panel is actually on screen, so arrow keys work right after a window
        restore / account switch.

        `IsShown()` alone is not enough: switching tabs (Alt+1/2/4) hides the
        PANEL container (`conversations_panel.Hide()`, `status_panel.Hide()`,
        ...) but never explicitly hides the list widgets inside it, so a list
        keeps reporting its own `IsShown()` as True forever after the last
        time it was shown — even while a sibling panel is the one actually
        visible. That made the global hotkey always land focus on the
        conversations list, even when the Status (or Archived) tab was the
        one on screen when the window was hidden. `IsShownOnScreen()` walks
        the whole ancestor chain instead, so it reflects the panel's real
        Hide()/Show() state too.
        """
        try:
            panel = getattr(self, "conversations_panel", None)
            lst = getattr(panel, "conversations_list", None) if panel else None
            if lst is not None and lst.IsShownOnScreen():
                lst.SetFocus()
                return
            archived = getattr(self, "archived_conversations_panel", None)
            archived_lst = (
                getattr(archived, "conversations_list", None) if archived else None
            )
            if archived_lst is not None and archived_lst.IsShownOnScreen():
                archived_lst.SetFocus()
                return
            status = getattr(self, "status_panel", None)
            status_lst = getattr(status, "_status_list", None) if status else None
            if status_lst is not None and status_lst.IsShownOnScreen():
                status_lst.SetFocus()
                return
            calls = getattr(self, "calls_panel", None)
            calls_lst = calls.current_list() if calls else None
            if calls_lst is not None and calls_lst.IsShownOnScreen():
                calls_lst.SetFocus()
                return
            for name in ("contacts_panel", "communities_panel", "channels_panel"):
                side = getattr(self, name, None)
                side_lst = getattr(side, "_list", None) if side else None
                if side_lst is not None and side_lst.IsShownOnScreen():
                    side_lst.SetFocus()
                    return
            # Last resort, and only when none of the lists above is on screen:
            # an ARCHIVED conversation open. ArchivedConversationsPanel shows
            # conversations_panel but hides its conversations_list, and hides
            # itself -- so every check above was False and focus landed
            # nowhere, the exact "arrows do nothing after restoring the window"
            # symptom this method exists to prevent. The navigable control in
            # that state is the open conversation's message list.
            messages = getattr(panel, "messages_list", None) if panel else None
            if messages is not None and messages.IsShownOnScreen():
                messages.SetFocus()
                return
        except Exception:
            logging.exception("[focus] restoring primary control focus failed")

    # Bound for a caller that lost the _teardown_started_lock race to wait
    # for the winning path's _teardown_complete_event before
    # self-terminating. Sized above ipc.py's _QUIT_RELEASE_POLL_SECONDS
    # (75s — the winning path's own teardown is bounded by that budget).
    # Bounded rather than indefinite: if the event is somehow never set,
    # this caller must still terminate on the user's original quit request.
    _TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS = 80.0
    # A quit that has not finished by then is stuck, and a windowless process
    # that keeps holding the instance lock is worse than an unclean exit: every
    # later launch just hands its request to it and returns, so WinZapp "never
    # opens again" until the machine restarts (reported with an update prompt
    # answered during startup; the audit log showed a process that finished
    # its teardown and then lived on for hours). Well above the graceful-stop
    # budgets, so a slow but healthy shutdown is never cut short. Note what a
    # forced exit skips: atexit and the rest of _stop_wpp_server(), so the Node
    # can outlive it and the next launch adopts it ("already listening").
    _QUIT_HARD_DEADLINE_SECONDS = 150.0
    # After the teardown is done the only thing left is os._exit(); this bounds
    # the wx calls in front of it (Hide, ExitMainLoop), which can block.
    _EXIT_HARD_DEADLINE_SECONDS = 8.0

    def real_exit(self):
        """Completely close WinZapp: graceful teardown, then terminate.

        Split into _perform_shutdown() (reversible teardown — close session,
        flush, stop Node, close DB) and _terminate_process() (the terminal
        os._exit). The IPC quit handler needs the teardown WITHOUT the immediate
        os._exit so it can flag `released` and reply to the initiating account
        before the process vanishes (see _ipc_quit).

        The teardown runs on a background thread, and that is not incidental:
        _perform_shutdown() calls _stop_wpp_server(), which waits out the
        graceful-stop budget (an HTTP request to close WhatsApp Web cleanly
        rather than taskkill'ing Chrome and risking its LevelDB credentials).
        Running that on the wx main thread stops the message loop from pumping,
        and Windows tags any window whose loop goes quiet for a few seconds as
        "Not Responding" — reported live as "Sair" leaving a frozen window on
        screen for tens of seconds. The window is hidden first so quitting
        still *looks* instant while the teardown finishes behind it.

        _ipc_quit() keeps calling _perform_shutdown() directly: it is already
        off the UI thread and needs the teardown to complete before it replies.
        See tests/test_shutdown_wait.py.
        """
        silence_for_exit(self)
        if not first_time(self, "_real_exit_started"):
            logging.info("[shutdown] real_exit() asked again; the first one is running")
            return
        # The safety net first: whatever fails below, the process still ends.
        _arm_hard_exit(self._QUIT_HARD_DEADLINE_SECONDS, "quit did not finish",
                       audit=getattr(self, "_shutdown_audit", None))
        cp = getattr(self, "conversations_panel", None)
        if cp is not None and hasattr(cp, "close_ai_media"):
            exit_step("ai media", cp.close_ai_media)
        # Let any live incremental noise-reduction session cancel itself and
        # clean its own spool while the teardown runs; the drain threads are
        # daemonic and end with the process regardless.
        controller = getattr(self, "_incremental_controller", None)
        if controller is not None:
            exit_step("incremental noise reduction", controller.shutdown)
        exit_step("hide window", self.Hide)

        def _teardown():
            did_work = False
            try:
                did_work = self._perform_shutdown()
            finally:
                if not did_work:
                    # Another path (a concurrent _on_end_session(), or a
                    # second overlapping quit) already owns teardown —
                    # terminating immediately could os._exit() the process
                    # while it is still mid _stop_wpp_server().
                    self._teardown_complete_event.wait(
                        timeout=self._TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS
                    )
                self._purge_account_if_requested()
                self._terminate_process()

        threading.Thread(target=_teardown, daemon=True, name="winzapp-shutdown").start()

    def _purge_account_if_requested(self):
        """Accounts > Manage > Delete on the only account, which is the one in
        use: with the browser stopped and the database closed, its files can
        finally be removed (account_removal.py). Anything left over is finished
        at the next start."""
        account_id = getattr(self, "_purge_account_on_exit", None)
        if not account_id or not first_time(self, "_purge_started"):
            return
        try:
            import account_removal
            deleter = getattr(self, "_neonize_session_deleter", None)
            account_removal.purge_account(
                self.registry, self.global_dir, account_id,
                deleter() if deleter else None)
        except Exception:
            logging.exception("[shutdown] removing the account failed")
        finally:
            # Held back by _stop_neonize_bridge() until the data was deleted.
            stop_bridge = getattr(self, "_stop_neonize_bridge", None)
            if stop_bridge:
                stop_bridge(force=True)

    def _perform_shutdown(self) -> bool:
        """Reversible shutdown: stop timers/threads, gracefully close the WPP
        session (waiting for its flush), stop the Node, close the DB. Does NOT
        exit the process, so it is safe to call from the IPC quit handler.

        Returns True if THIS call actually performed the teardown, False if
        another path already owns it. Callers must not treat False the same
        as True and immediately self-terminate — see
        _teardown_complete_event's own comment for why."""
        # Set FIRST, before anything else: _stop_wpp_server() below closes
        # the WPPConnect session itself, which — while our WebSocket is
        # still connected — arrives as an ordinary "connection closed" event
        # indistinguishable from a real disconnect. _set_wa_connected()
        # checks this flag and skips entirely, so quitting never announces
        # "modo offline ativado" in the moment before the process exits.
        #
        # Locked (not a plain getattr-then-set) so this can never race
        # _on_end_session() or a second concurrent call into this method.
        with self._teardown_started_lock:
            if getattr(self, "_shutting_down", False):
                return False  # another path already owns teardown
            self._shutting_down = True
        silence_for_exit(self)      # a quit that came by IPC or Ctrl+C
        exit_phase(self, "teardown begins")
        # The sound of a call (ringing, the other person's voice) goes first: it
        # needs no UI step, and the steps below can wait on the UI loop for
        # seconds. The call keys are let go before, so a key pressed meanwhile
        # cannot answer a call into a closing app.
        release_call_keys = getattr(self, "_release_call_hotkeys", None)
        if release_call_keys is not None:
            exit_step("call hotkeys", release_call_keys)
        if hasattr(self, "call_incoming_sound"):
            exit_step("ringing sound", lambda: self.call_incoming_sound.stop())
        exit_step("call audio", lambda: self._stop_voice_call_audio())
        exit_phase(self, "call audio stopped")
        try:
            from main_window.storage_runtime import stop as stop_storage_runtime
            exit_step("storage runtime", stop_storage_runtime, self)
            exit_step("typing sound", stop_typing_sound, self)
            cp = getattr(self, "conversations_panel", None)
            if cp is not None and hasattr(cp, "close_ai_media"):
                exit_step("ai media", wx.CallAfter, cp.close_ai_media)

            # Stop the presence keep-alive timer before tearing down. Also
            # cancel a pending debounced activate/deactivate — otherwise it
            # can fire mid-shutdown and spawn a presence POST + restart the
            # timer just stopped. wx.Timer belongs to the UI thread.
            def _stop_presence_timers():
                # wx timers and the idle filter belong to the UI thread.
                exit_step("away", getattr(self, "_stop_away", lambda: None))
                if hasattr(self, "_presence_timer") and self._presence_timer.IsRunning():
                    self._presence_timer.Stop()
                if (getattr(self, "_presence_debounce_timer", None) is not None
                        and self._presence_debounce_timer.IsRunning()):
                    self._presence_debounce_timer.Stop()

            exit_step("presence timers", run_teardown_step_on_ui_thread, _stop_presence_timers)
            if hasattr(self, "_online_presence_sender"):
                exit_step("presence sender", self._online_presence_sender.submit, None)
            release_buffer_keys = getattr(self, "_release_virtual_buffer_hotkeys", None)
            if release_buffer_keys is not None:
                exit_step("buffer hotkeys", release_buffer_keys)
            exit_step("default output follow", self._stop_default_output_follow)
            for identity in list(getattr(self, "_incoming_call_watchdogs", {})):
                exit_step("call watchdog", self._cancel_incoming_call_watchdog, identity)
            def _close_call_dialogs():
                for identity in list(getattr(self, "_incoming_call_dialogs", {})):
                    self._close_incoming_call_dialog(identity)

            exit_step("call dialogs", run_teardown_step_on_ui_thread, _close_call_dialogs)
            try:
                # The stream of a sound replayed after a device failure, held
                # so it is not cut off; idempotent, and a handle that is gone
                # is not an error (SoundSystem.release_retry_stream).
                self.sound_system.release_retry_stream()
            except Exception:
                logging.debug("[shutdown] releasing the replacement stream failed", exc_info=True)
            def _remove_tray_icon():
                if getattr(self, "tray_icon", None) is not None:
                    try:
                        self.tray_icon.RemoveIcon()
                        self.tray_icon.Destroy()
                    except Exception:
                        pass
                    self.tray_icon = None

            exit_step("tray icon", run_teardown_step_on_ui_thread, _remove_tray_icon)
            if hasattr(self, "message_queue"):
                exit_step("message queue", self.message_queue.stop)
            if getattr(self, "_update_checker", None) is not None:
                exit_step("update checker", self._update_checker.stop)
            if getattr(self, "_wpp_update_checker", None) is not None:
                exit_step("wpp update checker", self._wpp_update_checker.stop)
            # A WPPConnect update being built in the background runs npm and
            # Node of its own; they must not outlive the app.
            cancel_wpp_build = getattr(self, "cancel_wpp_background_update", None)
            if cancel_wpp_build is not None:
                exit_step("wpp background update", cancel_wpp_build)
            # A model, CUDA or whisper.cpp download running in the background
            # stops at its next check instead of writing on into a closed app.
            cancel_transcription = getattr(
                self, "cancel_transcription_background", None)
            if cancel_transcription is not None:
                exit_step("transcription background", cancel_transcription)
            # So do automatic and bulk transcriptions, killing their child
            # process and deleting the decrypted audio they made.
            stop_runs = getattr(self, "stop_transcription_runs", None)
            if stop_runs is not None:
                try:
                    stop_runs()
                except Exception as exc:
                    logging.warning("[shutdown] stopping transcriptions failed: %s",
                                    type(exc).__name__)
            # After the runs above were cancelled: a whisper.cpp server that
            # keeps a model loaded, ended now and not with the process.
            # Only if it was loaded this run: nothing to stop otherwise, and an
            # import is work the exit should not do.
            try:
                whisper_server = sys.modules.get("core.transcription.whisper_cpp_server")
                if whisper_server is not None:
                    whisper_server.stop_for_exit()
            except Exception:
                logging.warning("[shutdown] stopping the whisper.cpp server failed", exc_info=True)
            # The noise reducer's own process: os._exit() below skips atexit.
            try:
                from core.cuda_components import noise_worker_host
                noise_worker_host.stop_for_exit()
            except Exception:
                logging.warning("[shutdown] stopping the noise reducer failed", exc_info=True)
            try:
                from core.transcription import probe_worker
                probe_worker.stop_for_exit()
            except Exception:
                logging.warning("[shutdown] stopping the hardware probe failed", exc_info=True)
            try:
                from core import model_process
                model_process.stop_for_exit()
            except Exception:
                logging.warning("[shutdown] stopping the model process failed", exc_info=True)
            # Decrypted phone backups the import dialog cached in %TEMP%:
            # their atexit hooks never run either. Only when the importer was
            # loaded this run, otherwise there is nothing to release.
            importer = sys.modules.get("core.local_history_import.importer")
            if importer is not None:
                importer.release_decrypted_caches()
            # The settings first: settings.json is written now and the shared
            # file meanwhile, not after the seconds the Node stop takes.
            try:
                self._write_pending_settings_file()
            except Exception:
                logging.exception("[shutdown] writing the pending settings failed")
            # The mandatory local writes before the long Node stop, so a slow
            # stop cannot starve them; again after it, for what arrived meanwhile.
            exit_step("drafts early", save_drafts_before_exit, self)
            # The short waits here: the second pass waits its full time. Both are
            # counted in ipc._QUIT_RELEASE_POLL_SECONDS.
            exit_step("pending saves early", self._flush_pending_debounced_saves,
                      SESSION_END_ROUND_WAIT_SECONDS, EARLY_FLUSH_QUEUE_WAIT_SECONDS)
            exit_phase(self, "wpp server stopping")
            exit_step("wpp server", self._stop_wpp_server)
            exit_phase(self, "wpp server stopped")
            exit_step("pending saves", self._flush_pending_debounced_saves)
            exit_step("drafts", save_drafts_before_exit, self)
            writer = getattr(self, "_server_event_writes", None)
            if writer is not None:
                try:
                    writer.close(timeout=5.0)
                except Exception:
                    logging.exception("[shutdown] draining server-event writes failed")
            if hasattr(self, "db") and self.db is not None:
                try:
                    self.db.close()
                except Exception:
                    pass
            exit_phase(self, "database closed")
            return True
        finally:
            # Always, even on an exception above: a caller that lost the
            # lock race is blocked on this event before self-terminating —
            # leaving it unset would strand that caller for its full timeout.
            self._teardown_complete_event.set()

    def _flush_pending_debounced_saves(self, round_wait: float = FLUSH_ROUND_WAIT_SECONDS,
                                       queue_wait: float = FLUSH_QUEUE_WAIT_SECONDS):
        """Synchronously run any pending debounced save BEFORE it can be lost.

        _schedule_save() (0.15s debounce, chats/contacts -> self.db) and
        _schedule_save_settings() (2s debounce, settings.json) each leave a
        write sitting on its own daemon threading.Timer. Left alone, either
        DatabaseBridge.close() rejects it once ``_closing`` flips, or
        os._exit() kills the timer thread before it fires — os._exit()
        never waits for other threads. Cancelling and running the callback
        here, synchronously, beats both: the save runs on THIS thread before
        either death trap exists.

        Called from both _perform_shutdown() and _on_end_session()
        (WM_ENDSESSION) — the latter never calls _perform_shutdown(), so
        without this call here too a Windows shutdown/logoff would lose the
        same pending writes with no protection at all. *round_wait* is how long
        to wait for a save that is already running (shorter for Windows), and
        *queue_wait* the most to wait for each queue of writes already handed off
        (short for the pass before the Node stop: the last pass waits its full time).

        Not airtight: the WebSocket stays connected throughout
        _stop_wpp_server(), so a live event landing between this call
        returning and db.close() running could still schedule a fresh save
        that loses the same race. Narrows the window, does not close it.
        """
        # Writes handed off by the UI thread (LID mappings in identity.py, who
        # may send in each group in groups.py): they need the database, so they
        # go before it closes. Bounded, like the rest of shutdown: a database
        # stuck for good must not hold it.
        writer = getattr(self, "_identity_writer", None)
        if writer is not None and not writer.drain(queue_wait):
            logging.warning("[shutdown] %d ordered write(s) (LID mappings, group permissions) "
                            "still queued", writer.pending)
        with self._save_timer_lock:
            pending_chat_save = self._save_timer is not None
            # Also with no timer left: what a failed write put back (retries used
            # up, a chat the database refused), or what a running round holds.
            owed = getattr(self, "_dirty_chats", None)
            if not pending_chat_save and callable(owed):
                pending_chat_save = owed().unfinished()
            if pending_chat_save and self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
        if pending_chat_save:
            try:
                self._do_save(final=True, round_wait=round_wait)
            except Exception:
                logging.exception("[_flush_pending_debounced_saves] _do_save() failed")
        # What user actions queued on the bridge: a Windows logoff never
        # closes the database, so nothing else waits for it.
        wait = getattr(getattr(self, "db", None), "wait_for_event_writes", None)
        if wait is not None:
            wait(timeout=min(3.0, queue_wait))
        self._flush_pending_settings_save()

    def _flush_pending_settings_save(self):
        """The settings half of the flush: settings.json, then whatever
        global/app.json is still owed, both finished on this thread. Touches no
        database, so it is also safe while another path owns the teardown."""
        self._settings_flushing = True
        self._settings_flush_thread = threading.get_ident()
        try:
            self._write_pending_settings_file()
            self._flush_global_settings()
        except Exception:
            logging.exception("[_flush_pending_settings_save] failed")
        finally:
            self._settings_flushing = False
            self._settings_flush_thread = None

    def _write_pending_settings_file(self):
        with self._save_timer_lock:
            pending = getattr(self, "_settings_save_timer", None) is not None
            if pending:
                self._settings_save_timer.cancel()
                self._settings_save_timer = None
        # Also when the last save failed, and while one is being written on
        # another thread: os._exit() would kill it, and save_settings() waits
        # for it on the lock.
        lock = getattr(self, "_save_lock", None)
        if (pending or getattr(self, "_settings_unsaved", False)
                or (lock is not None and lock.locked())):
            try:
                self.save_settings(durable=True)
            except Exception:
                logging.exception("[_write_pending_settings_file] save_settings() failed")

    def _terminate_process(self):
        """Terminal exit — never returns.

        Hide immediately so quitting still feels instant to the user, then do
        the final wx ExitMainLoop + os._exit off the main thread so a slow
        teardown can't leave a window Windows would mark "Not Responding".
        """
        # Armed BEFORE the wx calls below: they are the ones that can block
        # (a cross-thread Hide() waits for a main thread that may be busy in a
        # modal loop), and a blocked exit is a zombie process.
        exit_phase(self, "process exit begins")
        _arm_hard_exit(self._EXIT_HARD_DEADLINE_SECONDS, "exit did not complete",
                       audit=getattr(self, "_shutdown_audit", None))
        try:
            self.Hide()
        except Exception:
            pass

        def _finish_exit():
            try:
                wx.GetApp().ExitMainLoop()
            except Exception:
                pass
            import os
            os._exit(0)

        threading.Thread(target=_finish_exit, daemon=True, name="window_lifecycle-finish_exit").start()
