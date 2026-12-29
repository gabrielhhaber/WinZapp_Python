"""Linux desktop notifications via org.freedesktop.Notifications (Gio D-Bus),
with a notify-send fallback.

Mirrors macos/winzapp_mac/notify_mac.py:
- Replaces the Windows-only WinRT toast pipeline in NotificationManager.
- Tracks notification IDs per chat tag (private, account-scoped hash) so a
  new message replaces that chat's notification, reading a chat closes only
  that chat's notification, and sweeping removes stale ones.
- Handles default click action ("default") and quick-reaction actions
  ("react:<emoji>") when the desktop daemon supports actions.
- Falls back cleanly to notify-send (no actions/callbacks) or spoken
  announcement if D-Bus notifications are unavailable.
- Provides post_plain()/remove_plain() for non-chat notifications.
"""

import logging
import shutil
import subprocess
import threading
import time

import wx

_lock = threading.Lock()
_bus = None
_sub_ids = []
_managers = []
_tag_to_id = {}       # toast tag -> freedesktop uint32 notification id
_id_to_meta = {}      # notification id -> dict(mgr, jid, key, focus, tag, plain_action)
_plain_to_id = {}     # plain identifier -> notification id
_MAX_TRACKED = 500


def _prune_tracked():
    while len(_id_to_meta) > _MAX_TRACKED:
        old_id = next(iter(_id_to_meta))
        meta = _id_to_meta.pop(old_id, None) or {}
        tag = meta.get("tag")
        if tag and _tag_to_id.get(tag) == old_id:
            _tag_to_id.pop(tag, None)
        plain = meta.get("plain_id")
        if plain and _plain_to_id.get(plain) == old_id:
            _plain_to_id.pop(plain, None)


def _on_signal(_conn, _sender, _path, _iface, signal_name, params, _user_data):
    try:
        nid = int(params.get_child_value(0).get_uint32())
    except Exception:
        return
    if signal_name == "NotificationClosed":
        with _lock:
            meta = _id_to_meta.pop(nid, None)
            if meta:
                tag = meta.get("tag")
                if tag and _tag_to_id.get(tag) == nid:
                    _tag_to_id.pop(tag, None)
                plain = meta.get("plain_id")
                if plain and _plain_to_id.get(plain) == nid:
                    _plain_to_id.pop(plain, None)
        return
    if signal_name != "ActionInvoked":
        return
    try:
        action = str(params.get_child_value(1).get_string())
    except Exception:
        return
    with _lock:
        meta = _id_to_meta.get(nid)
    if not meta:
        return
    plain_action = meta.get("plain_action")
    if plain_action is not None:
        wx.CallAfter(plain_action)
        return
    mgr = meta.get("mgr")
    jid = meta.get("jid")
    if mgr is None or not jid:
        return
    key = meta.get("key")
    if action.startswith("react:") and key:
        wx.CallAfter(mgr._do_react, jid, key, action.split(":", 1)[1])
        return
    if action == "default":
        wx.CallAfter(mgr._do_open, jid, meta.get("focus") or key)


def _ensure_bus():
    """Connect to the session D-Bus and subscribe to notification signals."""
    global _bus
    if _bus is not None:
        return _bus
    try:
        from gi.repository import Gio
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        for sig in ("ActionInvoked", "NotificationClosed"):
            sid = bus.signal_subscribe(
                "org.freedesktop.Notifications",
                "org.freedesktop.Notifications",
                sig,
                "/org/freedesktop/Notifications",
                None,
                Gio.DBusSignalFlags.NONE,
                _on_signal,
                None,
            )
            _sub_ids.append(sid)
        _bus = bus
        return _bus
    except Exception:
        logging.debug("[notify_linux] Gio D-Bus notifications unavailable", exc_info=True)
        return None


def _dbus_notify(replaces_id, title, body, actions, hints, expire_ms=-1):
    bus = _ensure_bus()
    if bus is None:
        return None
    from gi.repository import Gio, GLib
    res = bus.call_sync(
        "org.freedesktop.Notifications",
        "/org/freedesktop/Notifications",
        "org.freedesktop.Notifications",
        "Notify",
        GLib.Variant("(susssasa{sv}i)", (
            "WinZapp",
            int(replaces_id or 0),
            "",
            str(title),
            str(body),
            list(actions or ()),
            hints or {},
            int(expire_ms),
        )),
        GLib.VariantType("(u)"),
        Gio.DBusCallFlags.NONE,
        2000,
        None,
    )
    return int(res.get_child_value(0).get_uint32())


def _dbus_close(nid):
    bus = _ensure_bus()
    if bus is None or not nid:
        return
    try:
        from gi.repository import Gio, GLib
        bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "CloseNotification",
            GLib.Variant("(u)", (int(nid),)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
    except Exception:
        logging.debug("[notify_linux] CloseNotification failed for %s", nid, exc_info=True)


def _send_via_notify_send(title, body):
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        subprocess.Popen(
            [exe, "-a", "WinZapp", "--", str(title), str(body)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def _close_tag(tag):
    with _lock:
        nid = _tag_to_id.pop(tag, None)
        if nid is not None:
            _id_to_meta.pop(nid, None)
    if nid is not None:
        _dbus_close(nid)


def _build_actions(mgr, locked):
    if locked:
        return []
    actions = ["default", "Open"]
    for emoji in getattr(mgr, "_TOAST_REACTIONS", ()):
        actions.extend([f"react:{emoji}", mgr.i18n.t("notif_react_with").format(emoji=emoji)])
    return actions


def _dispatch(self, title, body, remote_jid, msg_key=None, *, sound_event=None, focus_key=None):
    from core.quiet_hours import is_quiet_hours_active
    from core.notification_decision import (
        DO_NOT_DISTURB, SILENCED_WHILE_QUEUED, SOUND_FAILED, SUPPRESSED, TOAST_FAILED,
        correlation_id, log_decision,
    )
    from core.notification_manager import (
        EDIT_SOUND_EVENT, REACTION_SOUND_EVENT, SILENT_SOUND_EVENT, format_locked_notification,
        format_toast_unread_suffix, reaction_silenced_now,
    )
    from core.utils import effective_unread_count

    tid = correlation_id(msg_key)
    quiet = is_quiet_hours_active()
    if quiet:
        log_decision(SUPPRESSED, tid, DO_NOT_DISTURB, channel="sound_and_speech")
    mw = getattr(self, "main_window", None)
    if (sound_event in (REACTION_SOUND_EVENT, EDIT_SOUND_EVENT)
            and reaction_silenced_now(mw, remote_jid)):
        log_decision(SUPPRESSED, tid, SILENCED_WHILE_QUEUED)
        return "silenced"
    if not quiet:
        try:
            wx.CallAfter(self._play_sound, remote_jid, sound_event, tid)
        except Exception as exc:
            log_decision(SOUND_FAILED, tid, type(exc).__name__)
    if title is None:
        return "sound_only"

    get_chat = getattr(mw, "get_chat", None)
    chat = get_chat(remote_jid) if callable(get_chat) else getattr(mw, "chats", {}).get(remote_jid)
    locked = bool(getattr(mw, "is_chat_locked", lambda _j: False)(remote_jid))
    if locked:
        title, body = format_locked_notification(
            effective_unread_count(chat or {}), self.i18n, getattr(mw, "app_name", "WinZapp"))

    self.i18n.get_language()
    suffix = ""
    if not locked and chat is not None and not chat.get("_unread_count_unsynced"):
        suffix = format_toast_unread_suffix(effective_unread_count(chat), self.i18n)
    full_body = f"{body}\n{suffix}".strip() if suffix else str(body)
    chat_key = self._chat_key(remote_jid)
    tag = self._toast_tag(remote_jid)
    group = self._toast_group()

    try:
        with _lock:
            replaces = _tag_to_id.get(tag, 0)
        from gi.repository import GLib
        hints = {
            "desktop-entry": GLib.Variant("s", "io.github.gabrielhhaber.WinZapp"),
            "suppress-sound": GLib.Variant("b", True),
        }
        nid = _dbus_notify(replaces, title, full_body, _build_actions(self, locked), hints)
        if nid is not None:
            with _lock:
                _tag_to_id[tag] = nid
                _id_to_meta[nid] = {
                    "mgr": self,
                    "jid": remote_jid,
                    "key": None if locked else msg_key,
                    "focus": None if locked else focus_key,
                    "tag": tag,
                    "group": group,
                }
                _prune_tracked()
            self._last_shown_at = time.monotonic()
            if suffix and chat is not None:
                self._ledger.note_shown_unread(chat_key, effective_unread_count(chat))
            return "toast_shown"
    except Exception:
        logging.debug("[notify_linux] D-Bus Notify failed; trying notify-send", exc_info=True)

    if _send_via_notify_send(title, full_body):
        self._last_shown_at = time.monotonic()
        if suffix and chat is not None:
            self._ledger.note_shown_unread(chat_key, effective_unread_count(chat))
        return "toast_shown"

    log_decision(TOAST_FAILED, tid, "POST_FAILED")
    if not quiet and sound_event != SILENT_SOUND_EVENT:
        self._announce_unshown(title, body)
    return "toast_failed"


def _remove_for_chat(self, jid):
    for tag in self._toast_tags(jid):
        _close_tag(tag)


def _remove_everything(self):
    group = self._toast_group()
    with _lock:
        to_close = [nid for nid, meta in _id_to_meta.items() if meta.get("group") == group]
        for nid in to_close:
            meta = _id_to_meta.pop(nid, None) or {}
            tag = meta.get("tag")
            if tag and _tag_to_id.get(tag) == nid:
                _tag_to_id.pop(tag, None)
    for nid in to_close:
        _dbus_close(nid)


def _sweep(self, read_keys, nothing_unread):
    tags = {tag for k in read_keys for tag in self._toast_tags(k)}
    for tag in tags:
        _close_tag(tag)


def _update_text(self, jid, count):
    # Updating a freedesktop notification via replaces_id can re-popup a banner
    # on several desktops (GNOME/KDE), so leave it until read or replaced.
    return


def post_plain(identifier, title, body, on_open=None):
    try:
        with _lock:
            replaces = _plain_to_id.get(identifier, 0)
        from gi.repository import GLib
        hints = {
            "desktop-entry": GLib.Variant("s", "io.github.gabrielhhaber.WinZapp"),
            "suppress-sound": GLib.Variant("b", True),
        }
        nid = _dbus_notify(replaces, title, body, ["default", "Open"] if on_open else [], hints)
        if nid is not None:
            with _lock:
                _plain_to_id[identifier] = nid
                _id_to_meta[nid] = {"plain_id": identifier, "plain_action": on_open}
                _prune_tracked()
            return True
    except Exception:
        logging.debug("[notify_linux] plain D-Bus notify failed", exc_info=True)
    return _send_via_notify_send(title, body)


def remove_plain(identifier):
    with _lock:
        nid = _plain_to_id.pop(identifier, None)
        if nid is not None:
            _id_to_meta.pop(nid, None)
    if nid is not None:
        _dbus_close(nid)


def install():
    from core import notification_manager as nm
    cls = nm.NotificationManager
    orig_init = cls.__init__

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        _managers.append(self)

    cls.__init__ = init
    cls._setup_toaster = lambda self: None
    cls._hide_active_banners = lambda self, new_tag="": None
    cls._remove_toast_for_chat = _remove_for_chat
    cls._remove_all_toasts = _remove_everything
    cls._sweep_system_notifications = _sweep
    cls._update_unread_text = _update_text
    cls._dispatch = _dispatch
