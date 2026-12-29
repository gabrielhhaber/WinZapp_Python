"""Linux window lifecycle: GTK/wx equivalents of Win32 ShowWindow calls.

Upstream's _on_close(), hide_to_tray() and restore_window() call
ctypes.windll.user32 directly. On Linux this keeps the exact same
close_action / tray / unsent-recording / exit-requested rules while driving
the window through standard wxGTK APIs.
"""

import logging

import wx


def restore_window(self, from_global_shortcut=False):
    from main_window.exit_silence import exit_requested
    if exit_requested(self):
        return
    update_title = getattr(self, "_update_title", None)
    if callable(update_title):
        try:
            update_title()
        except Exception:
            logging.exception("[title] refreshing on restore failed")
    self._window_hidden = False
    self.background_mode = False
    if self.IsIconized():
        self.Iconize(False)
    if not self.IsShown():
        self.Show(True)
    self.Raise()
    try:
        self.RequestUserAttention()
    except Exception:
        pass
    if hasattr(self, "conversations_panel"):
        wx.CallAfter(self.add_chats_to_ui)
    wx.CallAfter(self._focus_primary_control)


def _hide_frame(self):
    remember = getattr(self, "_remember_focus_before_hide", None)
    if callable(remember):
        remember()
    try:
        from main_window.window_lifecycle import stop_typing_sound
        stop_typing_sound(self)
    except Exception:
        pass
    lock = getattr(self, "lock_chat_vault", None)
    if callable(lock):
        lock(silent=True, show_conversations=False)
    cp = getattr(self, "conversations_panel", None)
    if cp is not None and hasattr(cp, "close_ai_media"):
        cp.close_ai_media()
    self.Hide()
    self._window_hidden = True
    sync = getattr(self, "_sync_online_presence", None)
    if callable(sync):
        sync()
    tray = getattr(self, "tray_icon", None)
    if tray is not None:
        try:
            tray.update_tooltip()
        except Exception:
            pass


def hide_to_tray(self):
    if getattr(self, "tray_icon", None) is None:
        return
    _hide_frame(self)


def on_close(self, event):
    from main_window.close_action import ask_close_action, close_decision, resolve_close_action
    from main_window.window_lifecycle import confirm_exit_with_unsent
    decision = close_decision(
        resolve_close_action(self.settings.get("general", {})),
        getattr(self, "tray_icon", None) is not None,
    )
    if decision == "ask":
        decision = ask_close_action(self) if event.CanVeto() else "exit"
        if decision == "cancel":
            event.Veto()
            return
    if decision == "exit" and event.CanVeto() and not confirm_exit_with_unsent(self):
        event.Veto()
        return
    if decision == "hide":
        _hide_frame(self)
        event.Veto()
    else:
        self.real_exit()


def install():
    from main_window import window_lifecycle as wl
    cls = wl.WindowLifecycleMixin
    cls.restore_window = restore_window
    cls._on_close = on_close
    cls.hide_to_tray = hide_to_tray
