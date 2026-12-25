"""The decision a received message ends in: sound, speech, banner or silence.

One place decides, for every way a message can arrive (the live event, and the
sync that stored it a moment earlier), what the user hears and sees: the sound
and speech of the open chat, the foreground announcement of another chat, or
the background notification. Each silent outcome names its reason in log.log
(core/notification_decision.py). The platform parts stay where they were: the
banner and the background sound are NotificationManager's, the sound is
core/sound_system.py's, speech goes through MainWindow.speak_output.
"""

import logging
import os
import time
import traceback


from core.away_mode import away_enabled, away_minutes, should_mark_open_chat_read, stay_online_enabled
from core.conversation_view import (
    archived_chat_stays_silent, archived_panel_is_shown, window_is_active,
)
from core.notification_burst import BANNER_ONLY, REFUSED, notification_allowed, notification_verdict
from core.notification_decision import (
    ALREADY_NOTIFIED, ALWAYS_SILENT, BURST_LIMIT, DECIDED_FLAG, DISPATCHED, MARKED_READ,
    NOTIFICATIONS_OFF, STAY_ONLINE_ACTIVE,
    RECEIVED, STALE, SUPPRESSED, RecentlyNotified, background_silence,
    correlation_id, foreground_silence, is_stale, log_decision,
)
from core.system_idle import system_idle_seconds
from core.utils import effective_unread_count


class IncomingNotificationMixin:
    """MainWindow's decision about an incoming message's notification."""

    def _attention_state(self):
        """(user_interface settings, idle seconds or None, away) right now."""
        ui = getattr(self, "settings", {}).get("user_interface", {})
        idle = system_idle_seconds() if stay_online_enabled(ui) else None
        if idle is not None:
            # Read receipts require recent input, even if presence stays
            # online during playback or the WinZapp Away switch is off.
            away = idle >= away_minutes(ui) * 60
        else:
            # Without system idle data, keep the usual open-chat rules.
            away = getattr(self, "is_user_away", lambda: False)()
        return ui, idle, away

    def _notify_incoming(self, msg: dict, remote_jid: str, chat, *,
                         ui, idle, away, arrived_at=None, source="live") -> bool:
        """Decide and start the notification of one incoming message.

        *source* says which path found it ("live" event, or "sync" when a sync
        stored it first); the answer is the same, and a message decided once is
        never decided again (RecentlyNotified).

        Returns False when the decision failed with an exception before anything
        was handed over (no sound, speech or banner started): the marks that
        say "decided" are taken back, so the redelivery of the same message (the
        sync, or a replay after a restart) can still announce it, once. After a
        hand-over the failure is only logged: repeating it could announce twice.
        """
        key = msg.get("key") or {}
        handed_over = []
        try:
            IncomingNotificationMixin._decide_incoming(
                self, msg, remote_jid, chat, ui=ui, idle=idle, away=away,
                arrived_at=arrived_at, source=source, handed_over=handed_over)
            return True
        except Exception as exc:
            # Where it failed, as file:line only: a traceback's last line can
            # carry message text or a JID.
            where = " < ".join(
                f"{os.path.basename(f.filename)}:{f.lineno}"
                for f in reversed(traceback.extract_tb(exc.__traceback__)[-4:]))
            logging.warning("[notif] id=%s decision failed with %s (handed over: %s) at %s",
                            correlation_id(key), type(exc).__name__, bool(handed_over), where)
            if handed_over:
                return True
            msg.pop(DECIDED_FLAG, None)
            recent = self.__dict__.get("_recently_notified")
            if recent is not None and key.get("id"):
                recent.discard((remote_jid, key.get("id")))
            return False

    def _decide_incoming(self, msg: dict, remote_jid: str, chat, *,
                         ui, idle, away, arrived_at, source, handed_over) -> None:
        key = msg.get("key") or {}
        tid = correlation_id(key)
        message_id = key.get("id")

        def silent(reason):
            log_decision(SUPPRESSED, tid, reason, source=source)

        def dispatched(**fields):
            # Right before the output call: from here a repeat could announce twice.
            handed_over.append(True)
            log_decision(DISPATCHED, tid, **fields)

        # Keyed by chat as well: ids are only unique within one conversation.
        decided = (remote_jid, message_id) if message_id else None
        notified = self.__dict__.setdefault("_recently_notified", RecentlyNotified())
        if decided in notified:
            return silent(ALREADY_NOTIFIED)
        notified.add(decided)
        log_decision(RECEIVED, tid, level=logging.DEBUG, source=source,
                     type=msg.get("messageType", "?"),
                     group=str(remote_jid).endswith("@g.us"))

        # Guard: a message older than a minute before this connection began is
        # a replay of something already seen (a backlog arriving), not news.
        ws = getattr(self, "ws", None)
        connected_at = (getattr(ws, "_connect_time", None) if ws else None) or time.time()
        if is_stale(msg.get("messageTimestamp"), connected_at, time.time()):
            return silent(STALE)

        # A reply to one of my own messages or an explicit @-mention always
        # breaks through a muted chat's suppression, everywhere (background
        # toast or foreground sound/speech) — the user still needs to know
        # about those regardless of the mute. Ignoring the mute entirely for
        # everything else is either always-on ("keep_muted_chats_silent_
        # when_open", default True — the original behavior) or only lifted
        # while that exact chat is the one currently open and the window is
        # focused (setting off) — see the two mute checks below.
        muted = self.is_chat_muted(remote_jid)
        locked = self.is_chat_locked(remote_jid)
        # A locked chat may also retain WhatsApp's archive flag, but the vault
        # has its own privacy-preserving notification policy and takes
        # precedence over archived-chat silence.
        archived = self.is_chat_archived(remote_jid) and not locked
        priority = muted and self._is_reply_or_mention_of_me(msg, remote_jid)
        # Check if the WinZapp window is currently active/focused
        window_active = window_is_active(self)

        always_silent = muted and not priority and self.settings.get("general", {}).get(
            "keep_muted_chats_silent_when_open", True
        )
        is_current_conv = self._is_open_conversation(remote_jid)
        # Read before notification filters. The read command clears old toasts
        # on the UI thread and already sends its network request in the background.
        if idle is not None:
            mark_read = not away
        else:
            tracking = away_enabled(ui)
            if always_silent and not tracking:
                return silent(ALWAYS_SILENT)
            mark_read = is_current_conv and should_mark_open_chat_read(
                enabled=tracking, away=away, window_active=window_active,
                focused_seconds=time.time() - getattr(self, "_last_activation_time", 0),
            )
        if mark_read:
            if idle is not None and not is_current_conv:
                # "Stay online" reads every chat while the computer is in use
                # (#1159); the notification that follows is still made.
                log_decision(MARKED_READ, tid, STAY_ONLINE_ACTIVE, idle_seconds=int(idle))
            self.mark_conversation_as_read(remote_jid, True)

        if always_silent:
            return silent(ALWAYS_SILENT)

        from core.notification_manager import (
            SILENT_SOUND_EVENT, format_notification_body,
            format_locked_notification,
        )

        body  = format_notification_body(msg, self, self.i18n)

        if window_active:
            # Muted + not the open conversation: stay silent even with the
            # window active (the "keep silent when open" setting only ever
            # exempts the chat that is actually open right now) — unless
            # it's a reply/mention, which always gets through.
            reason = foreground_silence(
                muted=muted, priority=priority, is_current_chat=is_current_conv,
                archived_stays_silent=bool(archived) and archived_chat_stays_silent(
                    is_current_conv, archived_panel_is_shown(self)))
            if reason:
                return silent(reason)

            # (An archived chat that is not the open one stays silent too,
            # unless the archived list is what is on screen: the same
            # foreground_silence() answer.)

            # A burst of messages arriving at once sounds and speaks for its
            # first few only (core/notification_burst.py).
            quiet = not notification_allowed(self, remote_jid)
            if quiet and not is_current_conv:
                return silent(BURST_LIMIT)

            if is_current_conv:
                # Scenario 1: message in the ACTIVE conversation. Neither the
                # sound nor the speech is the background toast this function's
                # general.notifications_enabled setting is meant to gate.
                if quiet:
                    log_decision(SUPPRESSED, tid, BURST_LIMIT, channel="open_chat")
                else:
                    dispatched(route="open_chat")
                    self._sound_and_speak_incoming(
                        msg, remote_jid, chat, body, locked=False,
                        is_current_conv=True, speak=self.output)
            else:
                # Scenario 2: message in a DIFFERENT conversation (window
                # active), or in a locked chat that is not the open one.
                dispatched(route="other_chat_in_front")
                self._sound_and_speak_incoming(
                    msg, remote_jid, chat, body, locked=locked,
                    is_current_conv=False, speak=self.output)
            return  # never send system toast when window is active

        # Window is not focused: a muted chat is never "open" from here, so
        # this is where "keep silent when open" (setting off) actually stops
        # exempting it — the chat being open only ever matters while the
        # window is active. A reply/mention still gets through, same as above.
        # Muted, archived or switched off in Settings: the one answer, with
        # its reason, before anything is built (core/notification_decision.py).
        reason = background_silence(
            muted=muted, priority=priority, archived=bool(archived))
        if reason:
            return silent(reason)

        # The virtual buffer speaks and sounds it itself, in the speech mode
        # the user picked, and shows a toast only when asked to: None while
        # it is off (main_window/virtual_buffer_speech.py).
        buffer_incoming = getattr(self, "_virtual_buffer_incoming", None)
        buffer_answer = (buffer_incoming(msg, remote_jid, chat, body, locked)
                         if buffer_incoming is not None else None)
        if buffer_answer in ("done", "toast"):
            handed_over.append(True)              # the buffer has spoken already
        if buffer_answer == "done":
            return
        buffer_spoke = buffer_answer == "toast"

        # Send system toast notification. general.notifications_enabled is
        # the ONLY thing this controls — it used to gate the whole function
        # above this point too, silently killing the foreground sounds/
        # announcements above (and, when a burst of messages included one in
        # a muted/archived chat before this point, nothing else) whenever the
        # user turned it off.
        if not self.settings.get("general", {}).get("notifications_enabled", True):
            return silent(NOTIFICATIONS_OFF)
        # Same burst limit as the foreground: sound, speech and toast alike.
        # The virtual buffer has counted this message already.
        banner_only = False
        if not buffer_spoke:
            verdict = notification_verdict(self, remote_jid)
            if verdict == REFUSED:
                return silent(BURST_LIMIT)
            # The sound ceiling is reached but this chat has not been announced
            # in this second: its banner still comes, without sound or speech.
            banner_only = verdict == BANNER_ONLY
        from core.notification_manager import (
            background_message_content, notification_content_level,
        )
        # How much the notification says (issue #258). A locked chat keeps its
        # own private wording at every level but "sound only".
        level = notification_content_level(self.settings)
        if level == "sound":
            if banner_only:
                return silent(BURST_LIMIT)       # nothing but a sound to give
            if hasattr(self, "notification_manager") and not buffer_spoke:
                dispatched(route="background", content="sound")
                self.notification_manager.send_sound_only(remote_jid)
            return
        if locked:
            title, body = format_locked_notification(
                effective_unread_count(chat), self.i18n, self.app_name
            )
        else:
            # Only "full" carries the text; a reply is one sentence with it.
            title, body = background_message_content(
                level, msg, self, self.i18n, body)

        # The toast is the ONLY announcement a backgrounded message gets.
        # Speaking it through AO2 here as well used to make every background
        # message arrive twice: once as "Nova mensagem de X: ..." straight
        # from accessible_output2, and again as the screen reader read the
        # toast banner Windows had just put on screen. That AO2 call was
        # added when the banner could silently never render at all (an
        # unregistered AUMID in dev mode — see _setup_toaster()); now that
        # the toast reliably shows in both source and frozen builds, the
        # unconditional announcement is pure duplication.
        #
        # The safety net stays, just moved to where the outcome is actually
        # known: NotificationManager._dispatch() speaks the message itself
        # when — and only when — it produced no banner, and
        # should_speak_background_message() covers the cases where no toast
        # is even attempted — otherwise a user with toasts off would be left
        # with nothing but the sound cue.
        from core.notification_manager import (
            announce_background_message, should_speak_background_message,
        )

        if should_speak_background_message(
            self.settings, hasattr(self, "notification_manager")
        ):
            # No toast at all (tray icon off). The virtual buffer has spoken
            # already; otherwise this line is the only announcement. Spoken
            # as "New message from <name>" already, so at "name" the neutral
            # line would only repeat it.
            if banner_only:
                return silent(BURST_LIMIT)       # no banner to make, and no speech to spare
            if not buffer_spoke:
                spoken_body = "" if (level == "name" and not locked) else body
                dispatched(route="background", channel="speech_only")
                announce_background_message(self, self.i18n, title, spoken_body)
            return

        # The unread suffix is deliberately NOT baked in here — see
        # NotificationManager._dispatch(), which appends it fresh right
        # before the toast is actually shown. A burst of messages queues
        # one notification per message, but _coalesce_pending() only
        # ever displays the newest one of a chat; that toast's body (formatted
        # here, at enqueue time) could still be showing the unreadCount
        # from the FIRST message of the burst — e.g. "1" — while several
        # more arrived (and incremented the real count) before the
        # worker thread got around to actually dispatching it. Reported
        # live as the toast's "✉️ N não lidas" line reading much lower
        # than what Alt+3 announced moments later in the same chat.
        if arrived_at is not None:
            # Everything WinZapp does between the socket event and handing the
            # toast to Windows. Anything beyond this is the OS notification
            # pipeline and the screen reader's own queue, which is exactly the
            # split the "demora 3 segundos pra ler" report needed and nobody
            # could make: no timestamp existed anywhere on this path.
            logging.info(
                "[notif-timing] id=%s: %.0fms from arrival to enqueue.",
                tid, (time.monotonic() - arrived_at) * 1000,
            )
        dispatched(route="background", channel="toast",
                     content=level)
        self.notification_manager.send(
            title, body, remote_jid, msg_key=msg.get("key"),
            sound_event=SILENT_SOUND_EVENT if (buffer_spoke or banner_only) else None)

