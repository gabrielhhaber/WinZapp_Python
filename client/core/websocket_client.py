import base64
from core.call_media_ownership import accepts_media_epoch, media_fields, next_stream_epoch
from core.call_audio_socketio import decode_remote_audio, socketio_binary_to_bytes
import logging
import threading
import time
import socketio
from core.reply_audio import KEY as REPLY_AUDIO, reply_audio_from_wpp
from core.sticker_sound import sticker_audio_from_wpp
from core.stickers import sticker_details_from_wpp, sticker_pack_from_wpp
from core.media_tab_order import MEDIA_SIZE_KEY, wpp_media_size
from core.poll_events import on_poll_response
from core.loopback_http import LoopbackDirectSession
from core.remote_message_star import on_star_changed
from core.remote_message_delete import on_message_deleted
from core.remote_chat_settings import on_chat_settings
from core.remote_chat_timer import on_chat_timer
from core.remote_message_pin import on_message_pin
from core.remote_chat_delete import on_chat_deleted
from core.remote_contact_state import on_contact_state
from core.remote_profile_picture import on_picture_changed
from core.remote_block_state import on_block_state
from core.remote_key_health import on_key_store_health
from core.remote_privacy_events import on_privacy_event
from core.remote_chat_clear import apply_remote_clear, chat_cleared_payload
import wx
from core.community_comments import comment_count, parse_reply_count_event, parse_reply_preview_event
from core.api_client import api_get, api_post
from core.connection_lifecycle import socket_client_is_current
from core.call_log import CALL_LOG_MESSAGE_TYPE, call_log_creator, call_log_payload
from core.call_teardown import drop_calls
from core.business_buttons import business_buttons
from core.channels import server_id_of
from core.chat_contact_names import find_contact_key
from core.profile_names import apply_profile_name
from core.commerce import (
    ORDER_MESSAGE_TYPE, ORDER_UPDATE_MESSAGE_TYPE, PRODUCT_MESSAGE_TYPE, order_payload,
    order_update_payload, product_payload,
)
from core.i18n import I18n
from core.message_edit import MESSAGE_EDIT, clean_message_id, server_marks_edited
from core.message_stars import remote_star_state
from core.reaction_echo import reaction_echo_keys, take_matching_send
from core.meta_ai import RICH_REPLY_FLAG, rich_response_text
from core.polls import poll_message_from_wpp
from core import channel_invites, group_invites
from core import events
from core.sync_contracts import observe_payload
from core.vcard_payload import contact_message_payload
from core.wpp_message_time import GUESSED_TIMESTAMP, wpp_message_seconds, wpp_time_is_real
from core.view_once import VIEW_ONCE_UNAVAILABLE_TYPE, is_view_once_unavailable
from core import old_sticker_packs
from core.utils import CONTEXT_SUB_KEYS, looks_like_binary_blob, looks_like_jid, _slim_quoted_message, parse_bool_flag as _parse_bool_flag

# ── Message delivery status ──────────────────────────────────────────────────
# The app's own scale (Baileys-shaped, what messages.status stores and what
# ui/conversations.py::_map_status renders): 2=sent, 3=delivered, 4=read,
# 5=played.  Two extra values make the states WhatsApp reports but the app used
# to swallow explicit:
STATUS_FAILED  = -1   # WhatsApp Web gave up on the send
STATUS_PENDING = 0    # created locally, not acked by the server yet

# WhatsApp's own ACK scale is WPP.whatsapp.enums.ACK:
#   -7 MD_DOWNGRADE, -6 INACTIVE, -5 CONTENT_UNUPLOADABLE, -4 CONTENT_TOO_BIG,
#   -3 CONTENT_GONE, -2 EXPIRED, -1 FAILED, 0 CLOCK, 1 SENT, 2 RECEIVED,
#   3 READ, 4 PLAYED, 5 PEER (acked by another of our own devices).
_ACK_TO_STATUS = {
    0: STATUS_PENDING,
    1: 2,
    2: 3,
    3: 4,
    4: 5,
    5: 2,
}


def ack_to_status(wpp_ack):
    """Translate a WhatsApp ACK into the app's status scale.

    Returns None when the ack is not one we understand — the caller must then
    leave the message's status alone. This used to be ``mapping.get(ack, 2)``,
    which reported *every* unrecognised ack as "sent": a FAILED (-1) ack, i.e.
    WhatsApp Web telling us the message will never leave the outbox, showed up
    in the UI as "Enviada". Silence and failure both have to be distinguishable
    from success here, since this is the app's only delivery feedback.
    """
    if not isinstance(wpp_ack, int) or isinstance(wpp_ack, bool):
        return None
    if wpp_ack < 0:
        # -1 FAILED and every more specific failure below it (expired, content
        # gone, too big, …) all mean the same thing to the user: not delivered.
        return STATUS_FAILED
    return _ACK_TO_STATUS.get(wpp_ack)


def _socketio_binary_to_bytes(value):
    """Compatibility entry point shared with the remote-video handler."""
    return socketio_binary_to_bytes(value)


def phone_code_error_is_rate_limit(data) -> bool:
    """Is this ``phoneCodeError`` payload WhatsApp refusing on quota grounds?

    The pairing-code quota is enforced per phone number on WhatsApp's side, so
    it outlives the session and the process — which is exactly why the first
    code after a dropped session fails while the second one works. Telling the
    user that is worth a dedicated message; "CompanionHelloError" is not.

    Read three ways on purpose. ``rateLimited`` is the flag the host.layer.js
    patch sets (checkQrCode on wppconnect <= 2.3.1, loginByCode on 2.3.2,
    which moved the minting there), and it is the one to trust — but it only
    exists once both the rebuilt WPPConnect Server and the re-applied
    node_modules patch are in place, and this has to keep working on an
    install that is only halfway there. The raw ``details`` blob carries
    WhatsApp's own answer
    (``{"name":"IQErrorRateOverlimit","value":{"text":"rate-overlimit",
    "code":429}}``) whatever the server-side version, so it is matched as text.
    """
    if not isinstance(data, dict):
        return False
    if data.get("rateLimited") is True:
        return True
    haystack = " ".join(
        str(data.get(key) or "") for key in ("name", "message", "details")
    )
    return "rate-overlimit" in haystack or "RateOverlimit" in haystack


def qr_within_startup_grace(announced, started, grace, now) -> bool:
    """Is a QR event still inside the slow-boot window, given the four
    values WebSocketClient._qr_within_startup_grace() reads off MainWindow?

    Module-level so the window itself can be tested without a MainWindow —
    see that method for what each value means and why the pair is read
    exactly the way check_wa_connection_http() reads it.
    """
    if announced:
        return False
    return (now - (started or 0)) < (grace or 0)


def _media_seconds(wpp_msg: dict):
    """Duration in whole seconds, or None when the payload never stated one.

    None and 0 are different answers and must stay that way. A voice note
    shorter than a second legitimately reports 0 — WhatsApp itself shows
    "0:00" for those — while a message whose duration simply never arrived
    (a forwarded media message echoed over the live socket, issue #43) has
    no duration at all. Writing 0 for both made the second case look like
    the first, so the UI stated a length that was certainly wrong instead of
    staying quiet about one it did not know.
    """
    dur = wpp_msg.get("duration")
    if dur is None:
        dur = wpp_msg.get("seconds")
    if dur is None and isinstance(wpp_msg.get("mediaData"), dict):
        dur = wpp_msg["mediaData"].get("duration")
    if dur is None or dur == "":
        return None
    try:
        return int(float(dur))
    except (TypeError, ValueError):
        return None


class WebSocketClient:
    # How long on_disconnect() waits, with the socket still down, before
    # declaring the app auto-offline. Was 5.0s — too short to ride out an
    # ordinary Wi-Fi power-save/NAT-rebind blip or a brief hiccup against the
    # local WPPConnect server (reported live as flipping to "modo offline"
    # far more often than any real WhatsApp outage would). python-socketio's
    # own reconnection backoff above (2s, doubling up to 60s) gets through
    # several attempts within this window before the app gives up and
    # believes it — a genuine outage is still caught either by this (a
    # little later) or by the 30-second HTTP health check regardless.
    _DISCONNECT_CONFIRM_SECONDS = 20.0

    # How many QR/pairing-code events may arrive with NO pairing dialog on
    # screen before the session that mints them is closed outright. WhatsApp
    # rotates roughly every 20-30s, so this is ~1 minute on an install that
    # never paired. On one that did it is that dialog's lifetime plus ~1
    # minute: there the _REPAIR_DIALOG_CONFIRM_EVENTS'th unattended event
    # opens the re-pairing dialog, and codes are attended for as long as it
    # stays up, so the _UNATTENDED_QR_LIMIT counted events only start once
    # the user dismisses it. Short enough that an app left open overnight on
    # a session WhatsApp already dropped does not ask for hundreds of codes
    # nobody will ever scan.
    _UNATTENDED_QR_LIMIT = 3

    # How many unattended QR/pairing-code events in a row are required before
    # the proactive re-pair dialog opens for a previously-paired account.
    # Was 1 (the very first event), which raced main.py's own, much more
    # careful check_wa_connection_http()/_act_on_unlink_decision() strike
    # machinery for the exact same underlying "unlinked" reading — a real
    # log captured that machinery logging "resuming — data preserved" (not
    # yet confirmed) on the SAME reading this dialog had already acted on
    # a QR event earlier for, seconds apart. Every other unlink-confirming
    # path in this codebase requires more than a single reading before
    # doing anything user-visible or destructive; this one now does too.
    #
    # What it buys is precisely that no single reading acts on its own —
    # not a guaranteed wait. Nothing on the unattended path dedups by
    # payload (the value check lives in _update_ui()'s `phone` refresh
    # branch, which needs a dialog on screen), so two socket emissions
    # carrying the SAME code satisfy this counter without any of WhatsApp's
    # ~20-30s rotation having passed. In the steady-state flood this was
    # written for the codes really are rotating and it does cost one
    # rotation, the same price every other confirmation here accepts for
    # not alarming a session that was only ever transiently unhappy; in a
    # boot-time burst it costs almost nothing, which is why
    # _qr_within_startup_grace() is a separate requirement rather than a
    # stronger version of this one. Still under _UNATTENDED_QR_LIMIT
    # either way, so the dialog is offered before the harsher close-session
    # action — and _handle_unattended_qr() offers it after that action too,
    # for the paired install a burst inside the grace window carried
    # straight past this counter.
    #
    # The halt itself moves by one event, in both directions, and that is
    # this counter's whole cost in codes actually requested from WhatsApp.
    # Measured on a paired install by counting past the limit rather than
    # stopping at it: outside the grace the halt lands on the 5th unattended
    # code instead of the 4th (this counter withholds the dialog for one
    # extra event, and the dialog is what used to reset the count); inside
    # the grace it lands on the 3rd instead of the 4th, since nothing resets
    # the count there at all. Bounded at +-1 either way — never a widening
    # window, which is the property that matters for an account that was
    # banned over code volume.
    #
    # The profile repair adds its own, separate allowance, and since issue
    # #203 it is spent BEFORE this counter's gates rather than after them:
    # the repair is tried on the first unattended code whenever a restore
    # would really start (_profile_restore_worth_trying(), main.py), inside
    # the startup grace or not, and only the dialog still waits for
    # confirmation. Its cost in codes, written down because an account was
    # banned over that number:
    #
    #   * one code starts the restore;
    #   * codes during the restore's flight are not counted and trigger
    #     nothing — the restore has already closed the session, and
    #     _handle_unattended_qr() explains why they are stragglers, three or
    #     four in the worst case (about 81 s of close, release wait, kill and
    #     settle, against a ~20-30 s rotation), and never for longer than
    #     _RESTORE_FLIGHT_IGNORE_SECONDS;
    #   * after it, a successful restore zeroes this counter on the restore
    #     thread (the burst was minted by the profile now moved aside) and a
    #     failed one leaves it where it stood, so the flood that follows is
    #     bounded by exactly the ceilings a flood with nothing to restore has
    #     — the dialog on the _REPAIR_DIALOG_CONFIRM_EVENTS'th counted code
    #     outside the grace, the halt on the _UNATTENDED_QR_LIMIT'th inside
    #     it — and cannot start a second restore, since the recovery stays
    #     latched until a connection proves the snapshot good.
    #
    # A restore that fails on an unconfirmed reading does not open the
    # dialog (_repair_gave_up() asks the gates again): the refused profile is
    # put back and its next code confirms. See
    # tests/test_qrcode_auto_repair_dialog.py::
    # TestTheProfileIsRepairedBeforeAskingTheUserToPair::
    # test_after_the_restore_the_flood_keeps_its_ceiling_and_no_more, and
    # tests/test_profile_recovery_wiring.py::
    # TestASuccessfulRestoreGivesBackTheQrFloodAllowance for the production
    # line the fake there stands in for.
    #
    # Once per recovery, and a launch is no longer bounded to one of those:
    # _recover_suspect_profile() latches, but a connection that comes back up
    # hands that latch straight back (main.py's _set_wa_connected() — a
    # snapshot that connected has proved itself and may be restored again if
    # it breaks later in the same run). That does not widen this window: the
    # re-arm now lives in the same branch as this counter's own
    # `self._unattended_qr_events = 0`, so the two are one event by
    # construction, and the second allowance can only ever be spent on a
    # second flood, which had its own full ceiling regardless.
    #
    # It used to live on the bare status string in
    # _note_status_for_profile_health(), which is a weaker reading — the live
    # isConnected() probe had not agreed yet. A CONNECTED the probe went on
    # to refuse gave the recovery back without giving the counter back, so a
    # second recovery could start mid-flood on an event the counter had
    # already counted; _handle_unattended_qr() returns the moment one starts
    # (`if mw._recover_suspect_profile(...): return`, above the halt), and
    # landing on the very event where `seen` reached _UNATTENDED_QR_LIMIT
    # stopped the halt being evaluated at all rather than postponing it,
    # because that test was `==` and `seen` only grows. Fixed in #209 by
    # moving the re-arm to the probe-agreeing branch. Issue #203 then opened a
    # second route of the same shape (a restore started on the limit's own
    # code and failed) and closed the whole class instead of that one route:
    # the halt now reads `seen >= limit` and its own latch, so no early
    # return can withhold it past the next code. The paragraph is kept
    # because the shape is worth recognising if the halt test is ever
    # touched again.
    #
    # Note what did NOT move with it: the generation ladder
    # (_profile_recovery_generation, which chooses WHICH snapshot a restore
    # reaches for) still resets on the status-string reading, deliberately —
    # it never interacts with this counter, and it needs to be re-asserted on
    # every poll rather than once per transition to survive a launch whose
    # pairing completes before prepare_sync() has opened the database. See
    # main.py's comment at that call site.
    #
    # Gating the re-arm on _wa_connected instead was the obvious alternative
    # and does not work: it delays the recovery by a whole poll (~30 s) and
    # breaks the case it was added for — _note_status_for_profile_health()
    # measured 11 s between a restored profile connecting and a superseded
    # session start force-killing its browser.
    _REPAIR_DIALOG_CONFIRM_EVENTS = 2

    # How long _handle_unattended_qr() leaves codes to a profile restore in
    # flight before counting them again. A restore closes the session first and
    # kills whatever still holds the profile within about 81 s at worst:
    # close-session's 10 s timeout; a 20 s release deadline whose last profile
    # scan (_chrome_pids_owning_session, 15 s timeout) can overrun it, 35 s;
    # the 15 s scan before the kill; and the post-kill settle, whose 5 s
    # deadline is only checked after a scan of up to 15 s and can start a
    # second one, ~20.5 s. A code arriving after more than twice that means the
    # browser survived all of it. taskkill itself has no timeout, which no
    # figure here can bound — that is what the ceiling below is for. The copy
    # itself can take longer than this on a slow disk; that does not matter,
    # because a restore
    # that got that far has no browser left to mint codes. Only a restore that
    # is slow AND still producing codes is ever counted — and for that one the
    # flood ceiling is worth more than protecting the copy.
    _RESTORE_FLIGHT_IGNORE_SECONDS = 180

    def __init__(self, main_window, connect, instance_name):
        self.main_window = main_window
        self.connect = connect
        self._session_token = instance_name
        self.instance_name = instance_name.split(":")[0]
        #Initialize i18n
        self.i18n = I18n(self.main_window)
        self.i18n.get_language()

        self.sio = socketio.Client(
            reconnection=True,
            reconnection_attempts=0,      # 0 = unlimited
            reconnection_delay=2,
            reconnection_delay_max=60,
            logger=False,
            engineio_logger=False,
            handle_sigint=False,
            http_session=LoopbackDirectSession(),   # the polling half of the stream
        )
        # WPPConnect Server emits all events on root "/" namespace via req.io.emit().
        # Registering handlers without namespace defaults them to "/" (root).
        self.sio.on("connect", self.on_connect)
        self.sio.on("disconnect", self.on_disconnect)
        self.sio.on("qrCode", self.on_wpp_qrcode)
        self.sio.on("session-logged", self.on_wpp_session_logged)
        self.sio.on("received-message", self.on_wpp_message_received)
        self.sio.on("onack", self.on_wpp_ack)
        self.sio.on("phoneCode", self.on_wpp_phone_code)
        self.sio.on("phoneCodeError", self.on_wpp_phone_code_error)
        self.sio.on("pairing-accepted", self.on_wpp_pairing_accepted)
        self.sio.on("status-find", self.on_wpp_status_find)
        self.sio.on("onpresencechanged", self.on_wpp_presence_changed)
        self.sio.on("chats-update", self.on_chats_update)
        self.sio.on("messages.update", self.on_messages_update)
        self.sio.on("onreactionmessage", self.on_wpp_reaction)
        self.sio.on("onpollresponse", lambda data: on_poll_response(self, data))
        self.sio.on("message-star-changed", lambda data: on_star_changed(self, data))
        self.sio.on("message-deleted-for-me", lambda data: on_message_deleted(self, data))
        self.sio.on("chat-settings-changed", lambda data: on_chat_settings(self, data))
        self.sio.on("chat-timer-changed", lambda data: on_chat_timer(self, data))
        self.sio.on("message-pin-changed", lambda data: on_message_pin(self, data))
        self.sio.on("chat-deleted", lambda data: on_chat_deleted(self, data))
        self.sio.on("contact-state-changed", lambda data: on_contact_state(self, data))
        self.sio.on("profile-picture-changed", lambda data: on_picture_changed(self, data))
        self.sio.on("block-state-changed", lambda data: on_block_state(self, data))
        self.sio.on("key-store-health", lambda data: on_key_store_health(self, data))
        self.sio.on("privacy-settings-changed", lambda data: on_privacy_event(self, data))
        self.sio.on("media-upload-progress", self.on_media_upload_progress)
        self.sio.on("media-download-progress", self.on_media_download_progress)
        self.sio.on("incomingcall", self.on_wpp_incoming_call)
        self.sio.on("callstate", self.on_wpp_call_state)
        self.sio.on("callmedia", self.on_wpp_call_media)
        self.sio.on("call:audio:remote", self.on_call_audio_remote)
        self.sio.on("call:video:remote", self.on_call_video_remote)
        self.sio.on("call:video:remote:stopped", self.on_call_video_remote_stopped)
        # These two handlers existed but were never registered — contact
        # name/photo updates and presence changes only ever reached the app
        # through onpresencechanged and the 5-minute contacts poll, so a
        # renamed contact or a fresh presence event could sit stale for
        # minutes. Registering them is a no-op if WPPConnect never actually
        # emits these two event names (both bodies are already wrapped in
        # try/except), so there is nothing to lose by listening for them too.
        self.sio.on("contacts.update", self.on_contacts_update)
        self.sio.on("presence.update", self.on_presence_update)
        self.sio.on("groups.update", self.on_groups_update)
        self.sio.on("announcement-replies", self.on_announcement_replies)
        self.sio.on("channels-changed", self.on_channels_changed)
        self.sio.on("offline-sync", self.on_offline_sync)
        self.sio.on("chat-cleared", self.on_chat_cleared)
        self.sio.on("event-changed", self.on_event_changed)
        self.sio.on("call-participants", self.on_call_participants)
        self.sio.on("onupdatelabel", self.on_wpp_label_update)

        # threading.Event used by on_continue() to wait for the phoneCode that
        # WPPConnect emits asynchronously via Socket.IO after /start-session.
        self._phone_code_event = threading.Event()
        self._phone_code_value: str = ""

        self._phone_code_error: str = ""
        self._phone_code_rate_limited: bool = False

        # Debounce timer for on_disconnect() — see that method.
        self._disconnect_timer = None
        self._disconnect_epoch = 0
        self._locally_sent_reaction_ids = {}

        # Diagnostic-only: how many "call:video:remote" frames Socket.IO has
        # delivered from Node, logged 1st/every 100th so a live call's log
        # shows whether frames the page bridge sent ever reach Python at all.
        self._call_remote_video_frames_received = 0

    def _consume_own_reaction_echo(self, msg):
        """True only for an echo of a reaction just sent by WinZapp."""
        reaction = (msg.get("message") or {}).get("reactionMessage") or {}
        reacted_key = reaction.get("key") or {}
        reaction_id = str((msg.get("key") or {}).get("id", ""))
        now = time.monotonic()
        local_ids = getattr(self, "_locally_sent_reaction_ids", None)
        if local_ids is None:
            local_ids = self._locally_sent_reaction_ids = {}
        self._locally_sent_reaction_ids = {
            event_id: created_at
            for event_id, created_at in local_ids.items()
            if now - created_at <= 60
        }
        if reaction_id and reaction_id in self._locally_sent_reaction_ids:
            return True
        pending = getattr(self.main_window, "_pending_own_reactions", None)
        lock = getattr(self.main_window, "_pending_own_reactions_lock", None)
        if pending is None or lock is None:
            return False
        # Matched with the chat, not just (message id, emoji): a message id is
        # only unique within its chat, and without it a reaction made on the
        # phone to another chat's message with the same id and emoji was
        # swallowed as this echo (core/reaction_echo.py).
        mw = self.main_window
        keys = reaction_echo_keys(
            (reacted_key.get("remoteJid"), (msg.get("key") or {}).get("remoteJid")),
            reacted_key.get("id", ""), reaction.get("text") or "",
            getattr(mw, "_lid_to_phone", {}), getattr(mw, "_phone_to_lid", {}))
        with lock:
            if take_matching_send(pending, keys, now) is None:
                return False
            if reaction_id:
                self._locally_sent_reaction_ids[reaction_id] = now
            return True

    def _clean_jid(self, jid_val):
        if not jid_val:
            return ""
        if isinstance(jid_val, dict):
            jid_val = jid_val.get("_serialized") or jid_val.get("id") or ""
        if not isinstance(jid_val, str):
            jid_val = str(jid_val)
        return jid_val.replace("@c.us", "@s.whatsapp.net")

    def on_connect(self):
        self._presence_delivery_generation = getattr(self, "_presence_delivery_generation", 0) + 1
        if hasattr(self.main_window, "_invalidate_contact_presence"):
            wx.CallAfter(self.main_window._invalidate_contact_presence)
            wx.CallAfter(self.main_window._refresh_open_contact_presence)
        logging.info("[WebSocketClient] WebSocket connected.")
        self._disconnect_epoch = getattr(self, "_disconnect_epoch", 0) + 1
        # Cancel any pending "confirm still disconnected" check from
        # on_disconnect() — we just reconnected, so that transient blip
        # never needs to be declared offline at all.
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None
        # Record when we connected so on_messages_upsert can use a stable
        # cutoff time rather than the ever-advancing time.time().
        self._connect_time = time.time()
        # This fires both on the initial connect and on every automatic
        # reconnect after a transport-level drop. on_disconnect() pauses the
        # MessageQueue by setting _wa_connected = False, but nothing else
        # reliably flips it back to True on a plain reconnect (WPPConnect
        # only re-emits "session-logged" around pairing/login, not on every
        # reconnect) — so a brief network blip could pause sending forever
        # even though WhatsApp itself never actually disconnected. Re-check
        # via HTTP and flush the queue so it self-heals like a manual resync.
        threading.Thread(target=self._recheck_connection_after_connect, daemon=True, name="websocket_client-recheck_connection_after_connect").start()

    def _recheck_connection_after_connect(self):
        try:
            if not socket_client_is_current(self):
                return
            self.main_window.check_wa_connection_http()
            if not socket_client_is_current(self):
                return
            if getattr(self.main_window, "_wa_connected", False):
                if hasattr(self.main_window, "message_queue"):
                    self.main_window.message_queue.flush()
                # Every Socket.IO (re)connect — not only the ones where
                # check_wa_connection_http() above also flips _wa_connected
                # from False to True — gets a catch-up sync opportunity.
                # WPPConnect's HTTP status can stay "CONNECTED" throughout a
                # purely transport-level Socket.IO drop (a brief network
                # blip too short for the 30s health check to ever see it as
                # down), so live messages.upsert events emitted during that
                # gap are simply gone — nothing else re-delivers them. This
                # is the client-side half of the "connection looks perfectly
                # stable yet a message silently never arrives, and F5 fixes
                # it" reports: was a live delivery gap, not a bug in how an
                # arrived message got processed. _sync_completed is reset so
                # trigger_sync_if_needed() is willing to run again; the
                # existing cooldown/backoff in that method still protects
                # against a flaky connection reconnecting every few seconds
                # turning this into a sync storm.
                self.main_window._sync_completed = False
                if hasattr(self.main_window, "trigger_sync_if_needed"):
                    self.main_window.trigger_sync_if_needed()
        except Exception:
            logging.exception("[WebSocketClient] _recheck_connection_after_connect error")

    def on_disconnect(self, reason=None):
        # python-socketio (5.12+) says why: the server timed out our pings,
        # the transport closed or errored, or we left. Every drop resyncs all
        # chats (_recheck_connection_after_connect), so it is logged.
        self._presence_delivery_generation = getattr(self, "_presence_delivery_generation", 0) + 1
        if hasattr(self.main_window, "_invalidate_contact_presence"):
            wx.CallAfter(self.main_window._invalidate_contact_presence)
        logging.info("[WebSocketClient] WebSocket disconnected (%s).", reason or "no reason given")
        # Debounced: python-socketio auto-reconnects on its own within a few
        # seconds for an ordinary transient blip (Wi-Fi/NAT power-save churn,
        # a brief hiccup against the local WPPConnect server) — declaring the
        # app offline immediately for every one of those used to flicker the
        # title/tray between connected/disconnected and, once
        # _recheck_connection_after_connect() saw the reconnect, force a full
        # resync every time — even though WhatsApp itself never actually went
        # down and outgoing sends (which go over the REST API, not this
        # socket) were never actually blocked. Wait _DISCONNECT_CONFIRM_SECONDS
        # and only declare it if the socket is STILL down by then; a genuine
        # outage is still caught either by this (a little later) or by the
        # 30-second health check regardless.
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
        self._disconnect_epoch = getattr(self, "_disconnect_epoch", 0) + 1
        epoch = self._disconnect_epoch

        def _confirm_still_disconnected():
            if (self._disconnect_epoch == epoch and socket_client_is_current(self)
                    and not self.sio.connected):
                self.main_window._set_wa_connected(False, "socket disconnected", False)

        self._disconnect_timer = threading.Timer(
            self._DISCONNECT_CONFIRM_SECONDS, lambda: wx.CallAfter(_confirm_still_disconnected)
        )
        self._disconnect_timer.daemon = True
        self._disconnect_timer.start()

    def on_connection_update(self, info):
        logging.debug(f"[WebSocketClient] event payload: {info}")
        #Checks the new connection state
        data             = info.get("data", {})
        connection_state = data.get("state", "")
        if connection_state == "open":
            # A confirmed live connection means any earlier logout is done
            # and re-pairing succeeded — clear the _handle_logout guard so a
            # genuinely new future logout is handled again instead of being
            # silently ignored as a stale duplicate.
            self._logout_handled = False
            # Store the user's own JID so self-chat detection and group-admin
            # checks have access to it throughout the session.
            wuid = data.get("wuid", "")
            if wuid:
                self.main_window.my_jid = wuid
                self.main_window.resolve_self_lid()
            # Mark WhatsApp as connected: this leaves automatic offline mode,
            # resumes the MessageQueue, clears the status text and retriggers a
            # sync that was skipped while the connection was down.
            self.main_window._set_wa_connected(True, "session-logged")
            if hasattr(self.main_window, "message_queue"):
                self.main_window.message_queue.flush()

            # Save the paired status so next startup knows pairing was fully completed.
            pi = self.main_window.settings.setdefault("privateinfo", {})
            if not pi.get("paired"):
                pi["paired"] = True
                self.main_window.save_settings()

            self.on_pairing_complete()

            # A pairing in progress that reaches "open" isn't necessarily
            # safe yet — WPPConnect's own Puppeteer/Chrome session can crash
            # moments later (confirmed live via wppconnect.log: a
            # "browserClose" event followed by taskkill errors for Chrome's
            # already-dead child processes) without Node.js itself going
            # down and, critically, without ever telling WinZapp anything
            # went wrong: the Socket.IO connection to the still-alive
            # WPPConnect Server process never drops, so on_connection_update
            # never gets a "close" to react to and the app just sits there
            # believing it's connected forever, with no window ever shown
            # and no error. This watchdog is the only check independent of
            # WPPConnect telling us anything: if this attempt hasn't
            # received real chat data by the time it fires, it treats the
            # pairing as failed on its own.
            if getattr(self.main_window, "_pairing_in_progress", False):
                self._start_pairing_watchdog()
        elif connection_state == "close":
            self.main_window._set_wa_connected(False, "session closed")

            # Detect permanent WhatsApp logout (status 401 = loggedOut).
            status_code  = (
                data.get("statusCode")
                or data.get("status")
                or (data.get("lastDisconnect") or {}).get("statusCode")
            )
            is_logout = (
                data.get("loggedOut", False)
                or status_code == 401
            )

            if self.main_window._self_inflicted_teardown_expected():
                # We are mid our own deliberate shutdown or a WPPConnect
                # Server auto-update — both POST /close-session themselves
                # with the WebSocket deliberately left connected throughout,
                # so this "close" is the direct, expected result of that
                # call, not WhatsApp unlinking anything. A self-inflicted
                # close is reported the exact same way as a real phone-side
                # logout (loggedOut=True / statusCode 401).
                return

            # A connection that closes again — for ANY reason, not just an
            # explicit 401/loggedOut — while a pairing attempt is still in
            # progress and before WPPConnect ever delivered real chat data
            # means WhatsApp never actually finished linking the device, even
            # though it may have briefly reported "open" and made WinZapp
            # announce itself as connected. _pairing_in_progress is a narrow
            # window (set when Connect.on_continue() starts, cleared once
            # messages.set arrives) specifically so this never fires for an
            # ordinary reconnect hiccup on an already-established, already-
            # synced account — only for a pairing that never truly completed.
            pairing_failed = (
                not is_logout
                and getattr(self.main_window, "_pairing_in_progress", False)
                and not getattr(self.main_window, "messages_set_completed", False)
            )
            if is_logout or pairing_failed:
                if pairing_failed:
                    logging.warning(
                        "[WebSocketClient] Connection closed during an active pairing "
                        "before the initial sync ever started (statusCode=%s) — "
                        "treating as a failed pairing.", status_code,
                    )
                    wx.CallAfter(self._handle_pairing_failed)
                else:
                    # Permanent logout: clear credentials and redirect to pairing.
                    wx.CallAfter(self._handle_logout)
            else:
                # Temporary disconnection (network glitch, WhatsApp session interrupted).
                # Mark WA as disconnected so the MessageQueue stops trying to send.
                # Do NOT show a blocking dialog — Baileys reconnects automatically and
                # fires connection.update(state=open) when it succeeds.  A blocking
                # dialog would freeze the UI and prevent that recovery.
                def _notify_disconnection():
                    mw = self.main_window
                    mw._set_wa_connected(False, "temporary disconnection")
                    mw.error_sound.play()
                    mw.output(self.i18n.t("wa_disconnected_temp"), interrupt=False)
                    mw._set_status(self.i18n.t("tray_wa_disconnected"))
                wx.CallAfter(_notify_disconnection)

    def _start_pairing_watchdog(self, timeout: float = 45.0):
        """
        Safety net for a pairing that reached "open" and is then never heard
        from again — no further Socket.IO event at all, not even a "close".

        Runs on a plain threading.Timer, independent of both the wx main
        thread and the Socket.IO background thread, specifically so it still
        fires even if one of those is stuck: the failure mode this exists
        for (WPPConnect's own Puppeteer/Chrome session crashing right after
        briefly reporting "open", confirmed live via wppconnect.log showing
        a "browserClose" event) leaves Node.js itself running and the
        Socket.IO connection to it intact, so nothing ever tells
        on_connection_update's "close" branch to react — the ordinary
        recovery path never gets a chance to run at all.
        """
        my_attempt = self.connect._pairing_attempt_id

        def _check():
            if self.connect._pairing_attempt_id != my_attempt:
                return  # superseded — cancelled, or a newer attempt started
            if not getattr(self.main_window, "_pairing_in_progress", False):
                return  # already resolved: synced, cancelled, or already recovered
            logging.warning(
                "[WebSocketClient] Pairing attempt still hadn't received real "
                "chat data %.0fs after appearing to open — treating as a "
                "failed pairing (watchdog).", timeout,
            )
            wx.CallAfter(self._handle_pairing_failed)

        t = threading.Timer(timeout, _check)
        t.daemon = True
        t.start()

    def _handle_logout(self):
        """Handle a permanent WhatsApp logout (device removed from account)."""
        self._reset_credentials_and_show_pairing("device_logged_out")

    def _handle_pairing_failed(self):
        """
        A pairing attempt appeared to succeed — WPPConnect briefly reported
        the connection as "open" and WinZapp announced it as connected — but
        it closed again before the initial sync ever started, meaning
        WhatsApp itself never actually finished linking the device (a
        rejected/timed-out pairing, reported live as the phone showing "Não
        foi possível conectar o dispositivo" seconds after WinZapp had
        already played the connected sound).

        Recovers exactly like a permanent logout: without this, the "close"
        branch of on_connection_update only recognizes explicit 401/loggedOut
        signals as a reason to reset and re-show the pairing dialog, so this
        kind of failure — which carries neither — left the app sitting
        indefinitely on a half-finished pairing with no error, no window,
        and no way back to the connection dialog.
        """
        self._reset_credentials_and_show_pairing("pairing_failed_msg")

    def _reset_credentials_and_show_pairing(self, message_key: str):
        """Shared recovery for _handle_logout()/_handle_pairing_failed().

        Runs on the wx main thread (via wx.CallAfter).  Shows an informative
        dialog, wipes the now-invalid credentials from settings, disconnects
        the socket, and opens the connection dialog so the user can re-pair.

        Multiple independent event paths can decide the same underlying
        problem happened (on_connection_update's 401/loggedOut check, its new
        failed-pairing check, and on_wpp_status_find's notLogged/
        disconnectedMobile check) and all schedule one of the two methods
        above via wx.CallAfter before any has run. Since CallAfter callbacks
        are dispatched one at a time on this same thread, a simple flag
        checked at entry is enough to make every call after the first a
        no-op — without it the error dialog appeared twice, credentials were
        wiped twice, and two pairing dialogs could end up stacked on screen.
        """
        if getattr(self, "_logout_handled", False):
            return
        self._logout_handled = True

        mw = self.main_window
        drop_calls(mw, "the account was unlinked")
        mw._wa_connected = False
        mw._pairing_in_progress = False
        mw.error_sound.play()

        wx.MessageBox(
            self.i18n.t(message_key),
            self.i18n.t("error").format(app_name=mw.app_name),
            wx.OK | wx.ICON_ERROR,
        )

        # Wipe the invalidated credentials so next startup goes to pairing.
        old_token = mw._get_wa_token()
        pi = mw.settings.setdefault("privateinfo", {})
        mw._set_wa_token("")
        pi.pop("WA_phone_number", None)
        # WA_phone_number_linked is not dropped here: mw.clear_local_data() a
        # few lines below drops it itself whenever it really emptied the
        # database — the order, and the condition, that keep the record from
        # being lost while the messages it names are still on disk. Which of
        # the two happens is decided by the state this runs in, not by the
        # event that got here: there are four entries (on_connection_update's
        # is_logout and failed-pairing branches, the pairing watchdog, and
        # on_wpp_status_find), and every one of them is reachable in either
        # state — an unlink done on the phone over a running, fully synced
        # session comes through the is_logout branch with no cold-start guard
        # anywhere on it. So: no database open yet — the whole startup half,
        # where a 401 or a pairing that never completed arrives before
        # prepare_sync() — means nothing is emptied and the key deliberately
        # survives, because the divergence check that runs after prepare_sync()
        # owns that case and can only act on a number it can still read.
        # Anything mid-session arrives with the database open, so it is emptied
        # and the key goes with the data it named.
        pi.pop("paired", None)
        mw.messages_set_completed = False
        mw.token = ""
        mw.save_settings()

        # Wipe all cached chats/contacts/media to avoid cross-account data leakage
        mw.clear_local_data()

        # Best-effort: close the WPPConnect session so Chrome is released.
        if old_token:
            def _close():
                try:
                    api_post(
                        f"{mw.wpp_server}:{mw.wpp_port}/api/{old_token}/close-session",
                        headers={"Authorization": f"Bearer {old_token}", "Content-Type": "application/json"},
                        timeout=5,
                    )
                except Exception:
                    pass
            threading.Thread(target=_close, daemon=True, name="websocket_client-close").start()

        # Disconnect the socket (may already be disconnecting).
        try:
            self.sio.disconnect()
        except Exception:
            pass

        # Reset connection state as if this were a fresh launch — see the
        # matching comment in main.py's _on_disconnect() for why: without
        # this, _set_wa_connected()'s startup grace window stays permanently
        # disabled after re-pairing (it only applies while
        # "never _wa_connect_announced"), so the first not-yet-settled check
        # right after the new pairing completes gets mistaken for a real
        # outage.
        mw._wa_connected = False
        mw._wa_connect_announced = False
        mw._auto_offline = False
        mw._wa_offline_strikes = 0
        mw._wa_startup_time = time.time()

        # Redirect to pairing dialog.
        self.connect.show_connection_dial()

    def on_pairing_complete(self):
        # End the dialogs' modal loops on the main thread to avoid wx
        # thread-safety issues. Guards against the case where the app is
        # already paired (no dialogs open).
        #
        # connection_dial (and pairing_dial, its child) are shown via
        # ShowModal() — Destroy()ing a dialog directly while its modal loop
        # is still running never signals that loop to unwind, so wx never
        # re-enables the parent window ShowModal() disabled when it started.
        # The dialog object goes away but the main window stays blocked for
        # input — reported live as "reconnected successfully, but the main
        # window was frozen/unusable and kept announcing 'connection
        # restored' in the background".
        #
        # EndModal() ONLY here — never Destroy(). Both dialogs already
        # Destroy() themselves right after their own ShowModal() call
        # returns (show_pairing_dial() / show_connection_dial() in
        # connect.py).
        #
        # Close ONLY the innermost modal here. pairing_dial is nested INSIDE
        # connection_dial's own modal loop (on_continue() opens it from a
        # button handler running inside connection_dial.ShowModal()), and wx
        # only allows EndModal() on the loop that is actually running.
        #
        # EndModal() does NOT unwind its loop immediately — it merely signals
        # it — and that still-running loop keeps dispatching pending events,
        # including any wx.CallAfter queued from within it. So closing
        # connection_dial from here was impossible: both inline and via a
        # CallAfter chained off this same handler ran while pairing_dial's
        # loop was still the running one, and wx rejected it with a hard
        # assertion ("IsRunning()" failed ... "Use ScheduleExit() on not
        # running loop"). log.log confirmed the ordering — the parent's close
        # attempt logged BEFORE "pairing_dial modal loop returned".
        #
        # connection_dial is therefore closed by show_pairing_dial() itself,
        # right after its own ShowModal() returns (see connect.py), which is
        # the only point where control is provably back in the parent's loop.
        def _end_innermost_dialog():
            # Phone-pairing flow: pairing_dial is on top, and closing it lets
            # show_pairing_dial() resume and close connection_dial in turn.
            if hasattr(self.connect, 'pairing_dial'):
                try:
                    dlg = self.connect.pairing_dial
                    # `if dlg` — not wx.IsDestroyed(dlg), which does not exist:
                    # that call raised AttributeError on every single pairing,
                    # so this whole block fell straight into the except below and
                    # neither EndModal() nor anything else ever ran. A wxPython
                    # wrapper whose C++ window is gone is falsy, which is the
                    # check connect.py already uses for this same dialog.
                    if dlg and dlg.IsModal():
                        logging.info("[on_pairing_complete] Ending pairing_dial modal loop.")
                        dlg.EndModal(wx.ID_OK)
                        return
                    logging.info("[on_pairing_complete] pairing_dial not modal — falling through to connection_dial.")
                except Exception:
                    logging.exception("[on_pairing_complete] Failed to end pairing_dial.")
                    return
            else:
                logging.info("[on_pairing_complete] No pairing_dial attribute — closing connection_dial directly.")
            # QR-code flow (or pairing_dial already gone): connection_dial is
            # itself the innermost running loop, so it can be ended here.
            if hasattr(self.connect, 'connection_dial'):
                try:
                    dlg = self.connect.connection_dial
                    # See the pairing_dial guard above for why this is `if dlg`.
                    if dlg and dlg.IsModal():
                        logging.info("[on_pairing_complete] Ending connection_dial modal loop.")
                        dlg.EndModal(wx.ID_OK)
                    else:
                        logging.info("[on_pairing_complete] connection_dial not modal — nothing to end.")
                except Exception:
                    logging.exception("[on_pairing_complete] Failed to end connection_dial.")
            else:
                logging.info("[on_pairing_complete] No connection_dial attribute — nothing to close.")

        logging.info("[on_pairing_complete] Scheduling dialog close via CallAfter.")
        wx.CallAfter(_end_innermost_dialog)


    @staticmethod
    def _extract_qr_payload(info) -> tuple:
        """(base64_image, pairing_code) from a 'qrCode' event, whatever its shape.

        WPPConnect Server emits, from exportQR() in createSessionUtil.ts:

            req.io.emit('qrCode', {data: 'data:image/png;base64,…', session: …})

        i.e. ``info["data"]`` is a *string*. This used to be read as
        ``info["data"]["qrcode"]["base64"]``, so every single event raised
        AttributeError on the string — swallowed by python-socketio, which runs
        with logging disabled, so nothing ever appeared in the log.

        The damage was not cosmetic: this handler is the only thing that
        refreshes the QR. WhatsApp rotates it roughly every 20 s, so the dialog
        was left showing the one-shot copy fetched from status-session when it
        opened, long expired by the time anyone pointed a phone at it — read as
        an invalid code. The pairing-code refresh path rode on the same event
        and was equally dead.

        Nested shapes are still accepted in case a different WPPConnect build
        wraps it, and top-level keys are used as a last resort.
        """
        if not isinstance(info, dict):
            return "", ""
        base64_img, pairing_code = "", ""
        raw = info.get("data")
        if isinstance(raw, str):
            base64_img = raw
        elif isinstance(raw, dict):
            inner = raw.get("qrcode")
            if isinstance(inner, dict):
                base64_img = inner.get("base64") or ""
                pairing_code = inner.get("pairingCode") or ""
            elif isinstance(inner, str):
                base64_img = inner
            base64_img = base64_img or raw.get("base64") or ""
            pairing_code = pairing_code or raw.get("pairingCode") or ""
        base64_img = base64_img or info.get("qrcode") or info.get("base64") or ""
        pairing_code = pairing_code or info.get("pairingCode") or ""
        return (base64_img if isinstance(base64_img, str) else "",
                str(pairing_code) if pairing_code else "")

    def on_qrcode_update(self, info):
        logging.debug(f"[WebSocketClient] event payload: {info}")
        # A live connection makes any QR event stale by definition — but being
        # *paired* deliberately does not, and testing it here disabled this
        # method's whole reason for existing. `paired` is written once on the
        # first successful pairing and only cleared on an explicit logout, so
        # on every install that has ever paired it is permanently True: the
        # early return fired unconditionally, and the proactive pairing dialog
        # below could never open again.
        #
        # That dialog exists for exactly the case this guard excluded — the
        # stored session can no longer be restored, so WPPConnect starts
        # emitting fresh QR codes while `paired` is still True. Without it the
        # user sits on "offline" with no explanation for minutes, until the
        # much slower confirmed-logout path finally reacts. See
        # tests/test_qrcode_auto_repair_dialog.py.
        #
        # Stale events from a previous session, which is what that guard was
        # reaching for, are already filtered upstream by
        # _belongs_to_this_session() and on_wpp_qrcode()'s own instance_name
        # check — this method never needed to re-decide it.
        if getattr(self.main_window, "_wa_connected", False):
            logging.info("[on_qrcode_update] WhatsApp already connected — ignoring qrCode event.")
            return
        base64_img, pairing_code = self._extract_qr_payload(info)
        if not base64_img and not pairing_code:
            logging.warning("[on_qrcode_update] qrCode event carried nothing usable: %r",
                            list(info.keys()) if isinstance(info, dict) else type(info).__name__)
            return
        logging.info("[on_qrcode_update] Refreshed QR (%d bytes of image, pairing_code=%s).",
                     len(base64_img), bool(pairing_code))

        def _update_ui():
            # Both refresh branches below are only meaningful while the pairing
            # dialog is genuinely on screen, and testing connection_mode alone
            # was the whole of a reported account ban.
            #
            # connection_mode is written once, when the user picks a pairing
            # method, and never reset: on an install that paired by QR it stays
            # "qrcode" for the rest of the process's life. So when WhatsApp
            # later dropped the session and WPPConnect went back to minting a
            # fresh code every ~20-30s, every one of those events took the
            # first branch — sound, "O QR-CODE foi atualizado" spoken over the
            # chat list, and a redraw of a dialog closed hours earlier — and,
            # being first in the chain, permanently shadowed the re-pairing
            # branch below, the only thing that would have said the session was
            # gone. The user stayed in the conversation list believing they
            # were online while the session asked WhatsApp for a new code every
            # half minute for as long as the app stayed open; the account was
            # banned. See tests/test_qrcode_unattended_session.py.
            #
            # The two refresh branches still test the on-screen dialog and
            # nothing else — they touch its widgets. Whether the codes are
            # *attended* is the wider question _pairing_attended() answers, and
            # it is the one the flood counter and the halt below key on.
            dialog_open = self.main_window._is_pairing_dialog_active()
            if self._pairing_attended():
                # Somebody is pairing: this is a wanted rotation, not an
                # unattended flood, whichever branch below ends up handling it.
                self.main_window._unattended_qr_events = 0
            if dialog_open and self.connect.connection_mode == "qrcode" and base64_img:
                # QR-CODE mode: update the image.
                #
                # "Updated" only once there is something to have updated. The
                # first code a user ever sees arrives here too — the single
                # status-session poll fires 71 ms after /start-session and
                # measured 5.4 s before this event — and announcing it as a
                # refresh is what made the QR seem to appear only on the second
                # try. display_qrcode_image() owns the first one, where it can
                # say the true thing at the moment it is actually on screen.
                if getattr(self.connect, "_qr_displayed", False):
                    self.main_window.pairing_code_updated_sound.play()
                    self.main_window.speak_output.output(self.i18n.t("qrcode_image_updated"))
                self.connect.display_qrcode_image(base64_img)
            elif dialog_open and self.connect.connection_mode == "phone" and pairing_code:
                # Pairing code mode: update the text field only if it still exists.
                # `if field` — not wx.IsDestroyed(field), which does not exist and
                # raised AttributeError here on every single rotated code. Caught
                # by the bare `except Exception: pass` this used to have, it made
                # WPPConnect's whole qrCode-carrying-a-pairingCode refresh path
                # silently dead: the dialog kept showing the first code while
                # WhatsApp had already rotated it. A destroyed wx wrapper is falsy
                # and any call on it raises RuntimeError, so the `and` below is the
                # whole guard needed (same idiom as connect.py's update_pairing_code).
                field = getattr(self.connect, "pairing_code_field", None)
                if field:
                    try:
                        current_val = field.GetValue().strip()
                        if current_val != pairing_code.strip():
                            self.main_window.pairing_code_updated_sound.play()
                            self.main_window.speak_output.output(self.i18n.t("qrcode_updated"))
                            field.SetValue(pairing_code)
                    except RuntimeError:
                        pass  # dialog destroyed between the check and the call
                    except Exception:
                        # Never let a refresh failure go unnoticed again — this
                        # bug hid behind a silent `pass` for exactly that reason.
                        logging.exception("[on_qrcode_update] Failed to refresh the pairing code field.")
            else:
                self._handle_unattended_qr()

        wx.CallAfter(_update_ui)

    def _pairing_attended(self) -> bool:
        """True while somebody is actually pairing, so the codes WPPConnect is
        producing are wanted rather than a flood nobody can consume.

        BOTH signals, for the same reason check_wa_connection_http()'s own
        early return consults both: _pairing_in_progress is the authoritative
        "do not touch the session" flag, and the on-screen dialog alone does
        not cover the whole pairing flow. on_pairing_complete() calls EndModal
        on both dialogs — so _is_pairing_dialog_active() goes False — while
        _pairing_in_progress stays set until messages.set arrives. On a fresh
        install `paired` is still False through that window, so three codes
        arriving in it (~60s of the first sync) would have sent /close-session
        to the session that had just paired, with the latch blocking the
        restart: the first sync killed, and no route back.
        """
        mw = self.main_window
        return bool(mw._is_pairing_dialog_active()
                    or getattr(mw, "_pairing_in_progress", False))

    def _qr_within_startup_grace(self) -> bool:
        """True while this (re)connect attempt has never yet confirmed a
        live WhatsApp connection and is still inside the same
        _WA_STARTUP_GRACE_SECONDS window check_wa_connection_http() gives a
        bare CLOSED/QRCODE status before it will trust it as anything more
        than a slow boot still settling.

        A previously-paired install that has genuinely lost its session can
        start emitting QR codes within seconds of a fresh (re)connect — a
        real log measured one 11 s after startup, while /list-chats was
        still 404ing because the session itself had not finished starting.
        Nothing about a QR event makes it immune to the exact race the
        startup grace exists for elsewhere; it only looks immune because,
        unlike a bare status string, a code is often also genuinely
        conclusive.

        Reads exactly the pair check_wa_connection_http()'s own
        `within_grace` reads, so the two windows open and close together.
        They are cleared as a pair by the four places that treat what
        follows as a fresh launch — MainWindow.__init__, _on_disconnect()
        (main.py), reset_state_for_resume() (connection_state.py) and
        _reset_credentials_and_show_pairing() (this file) — and
        NOT by _set_wa_connected(), which leaves _wa_connect_announced True
        and _wa_startup_time where it was. That is the right behaviour for
        this gate rather than a gap in it: once a connection has actually
        been confirmed, qr_within_startup_grace()'s own _wa_connect_announced
        check returns False on its own, so the clock under it no longer
        decides anything.
        """
        mw = self.main_window
        return qr_within_startup_grace(
            getattr(mw, "_wa_connect_announced", False),
            getattr(mw, "_wa_startup_time", 0) or 0,
            getattr(mw, "_WA_STARTUP_GRACE_SECONDS", 0) or 0,
            time.time(),
        )

    def _handle_unattended_qr(self):
        """A real QR/pairing code arrived that no refresh branch wanted.

        Usually that means no pairing dialog is on screen at all; see the
        guard below for the one case where a dialog-less code is still
        attended.

        Two things have to happen, and only the first one used to: tell the
        user, and stop the session asking WhatsApp for more codes.

        Telling the user is the proactive pairing dialog — WPPConnect only
        generates a code once it has already decided the stored session can't
        be restored, so a code with no dialog open is close to a reliable
        "you need to re-pair" signal on its own — closer than the coarse
        status-session string the health-check poll watches, which needs
        several minutes of confirmation to rule out a normal slow boot. Not
        immune to that same class of false positive, though, in two
        different ways: a code observed seconds into a (re)connect attempt
        races the same stored-session restore the status-session poll is
        still waiting on, so _qr_within_startup_grace() below withholds
        judgment for exactly the window that poll already gets
        (_WA_STARTUP_GRACE_SECONDS) — see
        tests/test_qrcode_auto_repair_dialog.py::TestStartupGraceWindow. And
        a single reading, however it arrives, is not what any *other*
        unlink-confirming path in this codebase accepts either — see
        _REPAIR_DIALOG_CONFIRM_EVENTS, which requires this one too.

        Both of those gates hold the DIALOG, and nothing else (issue #203).
        Repairing the profile comes first and does not wait for them: a code
        already proves the stored session failed to restore, and the earliest
        code is the last moment a restore can still help, since the halt's
        latch keeps even a restored profile from starting. The repair is tried
        early only when a restore would really start, because with nothing
        restorable it announces a dead end of its own; and codes arriving
        while it runs are left to it. See the branches below.

        Stopping the churn is the part whose absence got an account banned.
        `autoClose`/`deviceSyncTimeout` are pinned to 0 (client/api_patches/
        src/config.ts) so WPPConnect never closes a code-producing session on
        its own — deliberately, because a blind user needs unbounded time to
        pair. That is the right answer while somebody is looking at the
        dialog and the wrong one when nobody is: an app sitting in the tray
        with a dropped session kept re-requesting a code every half minute
        for hours. Nothing can consume those codes, so closing the session is
        pure gain here; the user re-pairs from the dialog, which starts a
        fresh session of its own.

        Wider than the branch it replaced in one more way: that one required
        base64_img, so an event carrying only a pairingCode escaped it
        entirely. Both kinds of code are equally unscannable with nobody
        watching, and equally worth a request to WhatsApp, so both count here.
        """
        mw = self.main_window
        if self._pairing_attended():
            # Reached with a dialog up whenever neither refresh branch wanted
            # the event (wrong mode, or a code of the other kind), and with no
            # dialog during the post-EndModal pairing window. Either way this
            # is not a flood: nothing to count, nothing to close. The counter
            # is already back to 0 — _update_ui() zeroes it for the same
            # condition before any branch runs.
            return
        restore_overdue = False
        if getattr(mw, "_profile_restore_in_flight", False):
            started = getattr(mw, "_profile_restore_started_at", 0.0) or 0.0
            restore_overdue = (started > 0 and time.monotonic() - started
                               >= self._RESTORE_FLIGHT_IGNORE_SECONDS)
        if getattr(mw, "_profile_restore_in_flight", False) and not restore_overdue:
            # A profile restore owns this session right now, and it is already
            # doing everything the two outcomes below exist for — so this code
            # gets neither, and is not counted.
            #
            # It is already the halt. _recover_suspect_profile()'s thread opens
            # with /close-session and then wait_for_profile_release(), which
            # kills whatever still holds the profile once its 20 s deadline
            # passes; and for the whole flight check_wa_connection_http() will
            # not issue /start-session, which is the only thing the halt's
            # latch adds. That last part rests on _profile_restore_in_flight
            # itself, not only on _recovery_restart_active: the latter has a
            # second owner (the power-resume restart) whose finally can clear it
            # mid-restore, so the auto-start block, the self-inflicted-teardown
            # check and that restart's own loop all read this flag too (the
            # review of issue #203 found the overlap). A restore stuck in its
            # copy has no browser left to mint codes with. What can still
            # arrive are stragglers from the session being closed: about 81 s
            # in the worst case (see _RESTORE_FLIGHT_IGNORE_SECONDS), so three
            # or four codes at WhatsApp's ~20-30 s rotation — more often none,
            # since a close-session that answers stops the page at once.
            #
            # And each outcome would do harm here. The halt latches
            # _qr_flood_halted, which blocks /start-session until the user
            # re-pairs — a profile restored a few seconds later would never be
            # started. The dialog would put the user one click from pairing a
            # new session over the very userDataDir restore_snapshot() may
            # still be writing, which core/profile_recovery.py calls
            # manufacturing the corruption it recovers from. That was the
            # KNOWN GAP recorded here before issue #203 made the in-flight
            # state explicit.
            #
            # Not counted, because a counted-but-skipped event is exactly how
            # a halt stops being evaluated (see the `>=` below). The count
            # resumes from where it stood if the restore fails, and from 0 if
            # it succeeds (the restore thread resets it).
            #
            # Bounded by _RESTORE_FLIGHT_IGNORE_SECONDS: a restore still in
            # flight past that, with codes still arriving, means the close and
            # the kill both failed to stop the browser, and an unbounded code
            # stream is the one outcome worse than either of the above.
            logging.info("[on_qrcode_update] code arrived while a profile "
                         "restore is closing this session — ignored.")
            return
        if restore_overdue:
            logging.warning(
                "[on_qrcode_update] a profile restore has been in flight for "
                "over %ds and codes are still arriving — counting them towards "
                "the flood ceiling again.", self._RESTORE_FLIGHT_IGNORE_SECONDS)
        seen = getattr(mw, "_unattended_qr_events", 0) + 1
        mw._unattended_qr_events = seen
        paired = bool(mw.settings.get("privateinfo", {}).get("paired"))
        confirmed = (not self._qr_within_startup_grace()
                     and seen >= self._REPAIR_DIALOG_CONFIRM_EVENTS)
        if (paired
                and not restore_overdue
                and not getattr(mw, "_auto_repair_dialog_shown", False)
                and not confirmed
                and mw._profile_restore_worth_trying()):
            # Recover early, confirm late (issue #203). The startup grace and
            # _REPAIR_DIALOG_CONFIRM_EVENTS were written against the
            # CONCLUSION — "you have to pair again", which costs the user their
            # history — not against the observation. Any code at all already
            # proves the observation: wa-js mints one only while unpaired and
            # unauthenticated, so the stored session has failed to restore (the
            # reasoning is written out in _halt_unattended_qr_session()'s
            # docstring, main.py). Holding the repair behind both gates meant a
            # flood spent entirely inside the grace — a fresh boot on a profile
            # WhatsApp had just refused — ran out _UNATTENDED_QR_LIMIT and hit
            # the halt with a good snapshot on disk nothing ever looked at, and
            # the halt's latch then kept even a later restore from starting.
            #
            # Gated on _profile_restore_worth_trying() and not merely on a
            # snapshot existing, because the gates still guard every
            # user-visible conclusion, and _recover_suspect_profile() reaches
            # one on its own when it cannot restore: the "profile corrupted"
            # sound, speech and modal, plus the latch and a rung of the
            # generation ladder. An install whose last shutdown was killed
            # rather than closed — routine, per CLAUDE.md — would otherwise get
            # that modal seconds after opening. So early, only a restore that
            # will really start; the confirmed branch below still calls the
            # recovery for everything else.
            #
            # Cost in codes requested from WhatsApp: the restore starts on the
            # first code instead of on the _REPAIR_DIALOG_CONFIRM_EVENTS'th
            # outside the grace or never inside it, and closes the session
            # itself. Codes during the flight are uncounted stragglers (see
            # above). After it, the flood has its full ceiling again and no
            # more: a restore that succeeds zeroes the counter, one that fails
            # does not, and neither can start a second restore, since the
            # recovery latches until a connection proves the snapshot good.
            if mw._recover_suspect_profile(
                    reason="WPPConnect minted a pairing code for a paired "
                           "install — the stored session could not be restored",
                    on_give_up=self._repair_gave_up):
                return
            # Nothing started after all — the disk changed between the check
            # and the recovery's own reading of it, or the recovery refused on
            # a browser that cannot start (practically unreachable here: a code
            # means a browser did start, and that refusal announces itself).
            # Not confirmed, so no dialog; the halt below still gets its say on
            # this very event.
        elif (
            paired
            and not restore_overdue
            and not getattr(mw, "_auto_repair_dialog_shown", False)
            and confirmed
        ):
            # Try to repair the profile before sending the user off to pair by
            # hand. This event is the *earliest and strongest* evidence that
            # the Chrome profile lost its login, and
            # _halt_unattended_qr_session() (main.py) is where that is spelled
            # out: by the time any code exists it has come through catchQR
            # (which fires only once getQrCode() returned a urlCode, the QR
            # itself) or from WPP.conn.startLinkDeviceCodeForPhoneNumber()
            # behind loginByCode's own wait for WhatsApp Web's auth state,
            # which refuses to mint at all for a registered session — and
            # wa-js produces neither while paired and authenticated. So the
            # stored session has already failed to restore, which is exactly
            # the condition the profile recovery exists for and the one
            # ProfileHealthTracker otherwise spends minutes inferring from
            # status-session strings.
            #
            # Measured on a real install on 2026-09-08: a clean Ctrl+Shift+Q
            # shutdown, and the next launch logged itself out 7 s into the page
            # load. The tracker counted INITIALIZING/CLOSED cycles at ~60 s
            # each and had reached 2 of 3 when the code arrived at t+2.4 min —
            # and _show_repair_dialog() then froze it there for good, because
            # check_wa_connection_http() returns immediately while a pairing
            # dialog is up, so the poll that feeds the tracker never ran again.
            # The restore was reachable by hand and never by the app; doing it
            # here removes the race instead of retuning it.
            #
            # A user who genuinely unlinked from their phone lands here too and
            # gets a snapshot whose credentials the server has already revoked.
            # That costs one cycle before the dialog appears after all —
            # _recover_suspect_profile() runs at most once per launch and calls
            # back when it gives up — against a re-pairing saved every time the
            # profile was the actual fault.
            #
            # Usually the recovery has already been tried by the early branch
            # above, on this flood's first code, and this call is refused by
            # its latch; it still runs because it is also what announces a
            # profile with nothing restorable, which the early branch
            # deliberately leaves to this confirmed reading.
            if mw._recover_suspect_profile(
                    reason="WPPConnect minted a pairing code for a paired "
                           "install — the stored session could not be restored",
                    on_give_up=self._repair_gave_up):
                return
            # Nothing was started (no snapshot, or the recovery budget is
            # already spent), so a human is the only way back — and that is
            # the judgment, not the observation. "Already spent" no longer
            # covers a restore still in flight: those codes return at the top
            # of this method, before anything is counted.
            self._show_repair_dialog()
            return
        if seen >= self._UNATTENDED_QR_LIMIT and not getattr(mw, "_qr_flood_halted", False):
            # Nobody is going to scan these, whichever case we are in. Reached
            # on the same event count regardless — deliberately NOT delayed by
            # the startup grace or the confirmation counter above, since the
            # ceiling on codes requested from WhatsApp is the half of this
            # protection an account was banned for not having.
            #
            # `>=` with the latch, not `==`. It used to be `==`, on the grounds
            # that _halt_unattended_qr_session() latches and asking again only
            # fills the log — and that made every early `return` above a way
            # to lose the halt outright rather than delay it, because `seen`
            # only grows past the limit afterwards. That was issue #202's
            # shape, and issue #203 added a second route of that kind (a
            # restore started, or given up, on the limit's own event). Reading
            # the latch instead makes the halt independent of which event it
            # lands on: the first unattended code at or past the limit halts,
            # and nothing after it does until something clears the latch — a
            # human reaching the pairing UI, or the connection coming back,
            # both of which also zero the counter.
            logging.warning(
                "[on_qrcode_update] %d QR/pairing codes generated with no "
                "pairing dialog on screen — closing the session so it stops "
                "requesting codes from WhatsApp.", seen,
            )
            mw._halt_unattended_qr_session()
            if getattr(mw, "_auto_repair_dialog_shown", False):
                # Already offered a way back, and dismissed: re-opening it on
                # every flood would hand the user a fresh dialog every minute.
                return
            # Two different states arrive here with nothing yet offered, and
            # `paired` is what tells them apart — _auto_repair_dialog_shown
            # cannot, since it is also False for a paired install the branch
            # above merely withheld (inside the startup grace, or before
            # _REPAIR_DIALOG_CONFIRM_EVENTS confirmed it). Both are reachable
            # in one flood: the grace is _WA_STARTUP_GRACE_SECONDS wide and
            # nothing on this path dedups a repeated code, so a boot-time
            # burst can spend the whole limit inside it.
            if paired:
                # A paired install whose session has just been closed by the
                # halt. It needs the same explanation the branch above would
                # have given it — the device_logged_out MessageBox — because
                # otherwise all it is told is that a session was closed, with
                # nothing said about the login it just lost or the re-pairing
                # it now has to do.
                #
                # play_sound=False because the halt has just played that very
                # same error_sound object. Replaying one stream ~0 ms later is
                # not heard as two cues — sound_lib restarts it, so it comes
                # out as a single truncated blip, the shape of clipped output
                # the focus_cloak work was written for (see CLAUDE.md).
                #
                # It buys nothing either: the halt's spoken line is cut
                # mid-sentence by the MessageBox's focus announcement no
                # matter what this flag says (output(interrupt=False) queues,
                # and the screen reader preempts on focus), and that
                # announcement says the same thing. So the second sound has
                # no cue left to carry. The MessageBox still raises its own
                # MB_ICONERROR system sound, which is a different sound and
                # not subject to that restart.
                self._show_repair_dialog(play_sound=False)
                return
            # Never paired: the branch above never ran because there is no
            # session to re-pair — and the halt is permanent until something
            # clears the latch, which only the pairing dialog does. Left alone
            # the app sits offline forever with no route to re-pair at all,
            # which is worse than the flood. Nothing can be lost by opening it
            # here (no session, no history, nothing paired), and the halt has
            # already played the error sound and said what happened, so this
            # skips the MessageBox _show_repair_dialog() adds — there is no
            # logged-out device to explain. The same latch is set so a
            # dismissed dialog does not get re-opened every minute.
            mw._auto_repair_dialog_shown = True
            mw.restore_window()
            self.connect.show_connection_dial()

    def _repair_gave_up(self):
        """A profile restore started from _handle_unattended_qr() has failed.

        Called by the restore thread through wx.CallAfter, with no arguments,
        queued directly behind _announce_profile_beyond_repair() — so the user
        has just been told the repair failed, with the error sound.

        It used to open the pairing dialog unconditionally, which was right
        while the restore could only start once both gates had passed. Issue
        #203 moved the restore in front of them, and a callback that ignored
        them would put the device_logged_out MessageBox and the pairing dialog
        (whose Cancel quits the app) on screen seconds into a boot, on one
        unconfirmed reading — the exact thing the gates are for. So they are
        asked again here, at the moment of giving up.

        Not opening it loses nothing. The failed restore has put the original
        profile back, the health poll restarts the session within ~30 s, and
        wa-js mints its next code on the same profile it refused; that code
        reaches _handle_unattended_qr() with the recovery latched, and goes on
        to the dialog or to the halt exactly as a flood with nothing to restore
        does.

        play_sound=False because _announce_profile_beyond_repair() has just
        played that very error_sound object and its MessageBox pumps the queue
        this callback sits in: two plays milliseconds apart on one stream are
        heard as a single truncated blip, not as two cues (the same defect the
        post-halt route in _handle_unattended_qr() is written around).
        """
        mw = self.main_window
        if (not bool(mw.settings.get("privateinfo", {}).get("paired"))
                or getattr(mw, "_auto_repair_dialog_shown", False)
                or self._pairing_attended()):
            return
        seen = getattr(mw, "_unattended_qr_events", 0)
        if (self._qr_within_startup_grace()
                or seen < self._REPAIR_DIALOG_CONFIRM_EVENTS):
            logging.info("[profile-recovery] restore failed on an unconfirmed "
                         "reading (%d code(s)) — waiting for the next code "
                         "before sending the user to pair.", seen)
            return
        self._show_repair_dialog(play_sound=False)

    def _show_repair_dialog(self, play_sound=True):
        """Tell a previously-paired user their session needs re-pairing, and
        put the pairing dialog in front of them straight away.

        Reached from _handle_unattended_qr() by three routes, and every one
        of them means the signal has been confirmed rather than acted on once.
        Two cleared that method's own bar — outside the startup grace window
        and confirmed by _REPAIR_DIALOG_CONFIRM_EVENTS consecutive readings,
        not a single one — and differ only in what the profile repair then
        did with it: called inline when _recover_suspect_profile() refused to
        start one (no snapshot, or the once-per-launch budget already spent),
        and through _repair_gave_up() for a restore that started and then
        failed — which may have started before the gates (issue #203), so
        that route checks them again at the moment of giving up rather than
        trusting the moment the restore began. The third runs when the
        grace/counter withheld those two and the flood then spent the entire
        _UNATTENDED_QR_LIMIT inside that window, which is a stronger reading
        still.

        The last two run behind something that has already played error_sound
        — _announce_profile_beyond_repair() on the give-up route, the halt on
        the third — which is what play_sound=False is for; see those call
        sites. The inline route keeps the sound: its no-snapshot sub-case
        announces too and so doubles the cue, but its budget-spent sub-case
        has played nothing at all, and one flag at one call site cannot tell
        them apart. A cue too many on a route that is sometimes silent is the
        safe direction to be wrong in; silence on a route that is sometimes
        the only cue is not. Either way, by the time this runs the signal
        is at least as solid as the coarse status-session string the poll
        watches (which needs several minutes of confirmation to rule out a
        normal slow boot). Surfacing the pairing dialog immediately —
        instead of leaving the user staring at "offline"
        for however long _AUTO_RESTART_LOGOUT_GRACE_SECONDS or the
        multi-minute unlink confirmation takes with no explanation — was an
        explicit, accepted tradeoff: this dialog's own Cancel/close buttons
        quit the app / drop the WebSocket for good, which is fine here
        specifically because a session that reached this point has nothing
        left to lose by closing — see the conversation this was decided in.
        _auto_repair_dialog_shown latches so a 20-30s QR refresh while the
        user is still deciding what to do doesn't pop a second nested dialog.
        """
        self.main_window._auto_repair_dialog_shown = True
        logging.warning(
            "[on_qrcode_update] Session needs re-pairing while "
            "previously paired, with no pairing dialog open — "
            "showing it proactively instead of waiting for the "
            "slower confirmed-logout detection."
        )
        # Same sound + MessageBox as the confirmed-logout path's own
        # _logout_with_warning() (main.py) — recognisable, expected
        # feedback that something happened, just without that path's
        # _on_disconnect() call (no data wipe). Also bring the window
        # to the foreground first: if it was minimized to the tray
        # (background mode), a modal dialog appearing behind/under
        # everything with no prior audible cue is easy to miss
        # entirely — reported live as exactly that.
        self.main_window.restore_window()
        if play_sound:
            self.main_window.error_sound.play()
        wx.MessageBox(
            self.i18n.t("device_logged_out"),
            self.i18n.t("error").format(app_name=self.main_window.app_name),
            wx.OK | wx.ICON_ERROR,
        )
        self.connect.show_connection_dial()

    def on_messages_set(self, info):
        self.main_window.messages_set_completed = True
        # Real chat data has arrived — this pairing (if one was in progress)
        # has genuinely succeeded, so it's no longer at risk of being treated
        # as a failed pairing by on_connection_update if the socket later
        # drops for an ordinary/unrelated reason.
        self.main_window._pairing_in_progress = False
        # _try_start_sync_thread() atomically checks "already running or
        # already completed" and starts self.sync_thread under a lock —
        # WPPConnect sends messages.set in multiple batches during initial
        # sync, and this same method also gets called directly (not via a
        # real messages.set event) elsewhere, so more than one caller can
        # race to start a sync within milliseconds of each other. A plain
        # is_alive() check here (the old code) has a gap between checking
        # and starting that another thread's own check can land in — two
        # sync threads running at once was reported live as "sincronizando
        # conversas" announced twice and, worse, concurrent writes to the
        # single DatabaseBridge connection failing outright and flooding the
        # screen with error dialogs.
        self.main_window._try_start_sync_thread()

    def on_messages_upsert(self, info):
        """
        Handle real-time incoming messages from the WPPConnect.

        In WPPConnect v2 the websocket envelope is
          {"event": "messages.upsert", "instance": ..., "data": {<message>}, ...}
        where "data" is a single message object (key, pushName, message,
        messageType, messageTimestamp, ...).
        """
        try:
            # Process real-time messages directly. Main window's on_new_message
            # already deduplicates based on the message ID to prevent duplicate historical entries.

            msg = info.get("data", {})
            if not isinstance(msg, dict) or not msg.get("key"):
                return

            # See on_wpp_message_received()'s own breadcrumb for why this is
            # unconditional — pins down exactly which branch below (history-
            # sync echo, own-send echo, or a genuine live dispatch) a given
            # message id took, instead of only knowing the event arrived.
            key = msg.get("key", {})
            # quoted= is what settles "the reply shows a quote in WinZapp but
            # not on WhatsApp": the echo is WhatsApp's own record of the send,
            # so a reply echoed back without a stanzaId never carried one.
            ctx = msg.get("contextInfo")
            logging.info(
                "[WebSocketClient] on_messages_upsert: id=%s remoteJid=%s fromMe=%s "
                "type=%s isMdHistoryMsg=%s quoted=%s",
                key.get("id", ""), key.get("remoteJid", ""), key.get("fromMe"),
                msg.get("messageType", ""), msg.get("isMdHistoryMsg"),
                (ctx.get("stanzaId") or "-") if isinstance(ctx, dict) else "-",
            )

            # ── Skip history-sync echoes ───────────────────────────────────────
            # WPPConnect/Baileys fires messages.upsert for historical messages
            # (isMdHistoryMsg=True) during its initial sync phase. These are
            # normally the same records already fetched by sync_chat_messages via
            # the REST API and placed in the correct chronological position, so
            # treating them as live new messages would append them at the bottom
            # of the conversation as if they had just been sent — dispatch them
            # to the historical handler to be saved silently instead.
            #
            # WPPConnect can also tag a genuinely new message with this flag.
            # Use the stable socket connection time to distinguish it from a
            # replayed chunk: old timestamps stay silent even after list-chats
            # has already populated self.chats, while current messages retain
            # notifications, sound and unread handling.
            if msg.get("isMdHistoryMsg"):
                key = msg.get("key", {})
                remote_jid = self.main_window._normalize_jid(key.get("remoteJid", ""))
                raw_timestamp = msg.get("messageTimestamp") or msg.get("timestamp") or 0
                try:
                    message_timestamp = float(raw_timestamp)
                    if message_timestamp > 1_000_000_000_000:
                        message_timestamp /= 1000
                except (TypeError, ValueError):
                    message_timestamp = 0
                predates_connection = (
                    message_timestamp > 0
                    and message_timestamp < getattr(self, "_connect_time", 0) - 5
                )
                # The Store may name a known phone conversation by its LID
                # (or vice versa). Fresh history-flagged arrivals still need
                # live unread/notification handling for that existing chat.
                aliases = {remote_jid}
                for mapping_name in ("_lid_to_phone", "_phone_to_lid"):
                    alternate = getattr(self.main_window, mapping_name, {}).get(remote_jid, "")
                    if alternate:
                        aliases.add(self.main_window._normalize_jid(alternate))
                known_chat = any(jid in self.main_window.chats for jid in aliases)
                if predates_connection or not known_chat:
                    wx.CallAfter(self.main_window.on_historical_message, msg)
                    return
                # Chat already known/synced — fall through to live handling below.

            # Extract JID mapping from WebSocket message
            self.main_window._extract_lid_mapping(msg)
            # fromMe=True can mean two things:
            #   (a) WinZapp sent this message via MessageQueue — already rendered
            #       in the UI; the WebSocket echo must be ignored.
            #   (b) The user sent this message from another device (phone, official
            #       Windows app) — must be added to the conversation like any
            #       incoming message (but without playing a notification sound).
            # We distinguish the two cases via _own_sent_ids, which is populated
            # by MessageQueue immediately after the API returns the real message ID.
            if msg.get("key", {}).get("fromMe", False):
                if msg.get("messageType") == "reactionMessage":
                    # fromMe also covers reactions made on linked devices. Only
                    # suppress one that matches a reaction WinZapp just sent.
                    if self._consume_own_reaction_echo(msg):
                        return
                msg_id = msg.get("key", {}).get("id", "")
                _lock = getattr(self.main_window, "_own_sent_ids_lock", None)
                if _lock is not None:
                    with _lock:
                        _is_own = msg_id and msg_id in self.main_window._own_sent_ids
                else:
                    _is_own = msg_id and msg_id in getattr(self.main_window, "_own_sent_ids", set())
                if _is_own:
                    return  # echo of our own send — skip
                # Otherwise: sent from another device — fall through to on_new_message
            wx.CallAfter(self.main_window.on_new_message, msg)

        except Exception:
            logging.exception("[WebSocketClient] on_messages_upsert error")

    def on_groups_update(self, info):
        from core.remote_group_events import on_groups_event
        on_groups_event(self, info)

    def on_messages_update(self, info):
        """
        Handle messages.update — delivery/read status changes for sent messages.

        WPPConnect v2 sends:
          {"data": [{"key": {"id": ..., "remoteJid": ..., "fromMe": true},
                     "status": "READ"|"DELIVERY_ACK"|"SERVER_ACK",
                     "update": {"status": 4}}]}
        """
        try:
            if not isinstance(info, dict) or not self._belongs_to_this_session(info):
                return
            data = info.get("data", [])
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list):
                return
            for update in data:
                if not isinstance(update, dict):
                    continue
                if not update.get("key", {}).get("fromMe"):
                    continue
                wx.CallAfter(self.main_window.on_message_status_update, update)
        except Exception:
            logging.exception("[WebSocketClient] on_messages_update error")

    def on_chats_update(self, info):
        """
        Handle chats.update — partial chat state changes (e.g. unreadCount reset
        when the user reads messages on another device via app-state sync).

        WPPConnect emits:
          {"data": [{"remoteJid": ..., "unreadCount": 0, ...}]}
        """
        try:
            if not isinstance(info, dict) or not self._belongs_to_this_session(info):
                return
            note_live = getattr(self.main_window, "_note_live_wpp_event", None)
            if note_live:
                note_live()
            data = info.get("data", [])
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list):
                return
            for chat_update in data:
                if not isinstance(chat_update, dict):
                    continue
                jid = chat_update.get("remoteJid") or chat_update.get("id", "")
                if not jid:
                    continue
                unread = chat_update.get("unreadCount")
                if unread is not None:
                    try:
                        unread = int(unread)
                    except (TypeError, ValueError):
                        continue
                    # What the chat held before this change, when the page was
                    # able to tell us (see createSessionUtil.ts's
                    # onUnreadCountChanged). It is what separates "the user
                    # read this on their phone" (fell from N>0 to 0) from a
                    # chat merely being loaded into WhatsApp Web's Store,
                    # which reports 0 with nothing behind it. None = unknown.
                    previous = chat_update.get("previousUnreadCount")
                    try:
                        previous = int(previous) if previous is not None else None
                    except (TypeError, ValueError):
                        previous = None
                    # WhatsApp uses -1 as a sentinel for a chat manually
                    # marked unread. Downstream code works with badge counts,
                    # where that state is one unread item. Normalize both the
                    # new and previous values so a subsequent -1 -> 0 is also
                    # recognized as a confirmed remote read.
                    if unread < 0:
                        unread = 1
                    if previous is not None and previous < 0:
                        previous = 1
                    # Logged on arrival, before any of MainWindow's guards can
                    # discard it: this is the only place that can tell "WhatsApp
                    # Web never emitted the event" apart from "it arrived and
                    # something dropped it", and the whole path used to be
                    # silent — a read made on the phone that never reached the
                    # badge left no trace at all in log.log to work from.
                    logging.info(
                        "[unread] chats-update in: %s unread=%s previous=%s",
                        jid, unread, previous,
                    )
                    wx.CallAfter(
                        self.main_window.on_chat_unread_update,
                        jid, unread, previous,
                    )
                
                archive = chat_update.get("archive") if chat_update.get("archive") is not None else chat_update.get("archived")
                if archive is not None:
                    # bool("false") is True — parsing this the naive way is how
                    # conversations that were never archived on WhatsApp kept
                    # jumping into the Archived tab. Only act on a value we can
                    # actually interpret.
                    archived_flag = _parse_bool_flag(archive)
                    if archived_flag is not None:
                        wx.CallAfter(self.main_window.on_chat_archive_update, jid, archived_flag)

                # Handle pin/unpin updates in real-time
                pin = chat_update.get("pin")
                if pin is not None:
                    if isinstance(pin, str):
                        if pin.lower() == "true": pin = True
                        elif pin.lower() == "false": pin = False
                        else:
                            try: pin = float(pin)
                            except ValueError: pin = None
                    is_pinned = False
                    if isinstance(pin, bool):
                        is_pinned = pin
                    elif isinstance(pin, (int, float)):
                        # Matches the threshold get_remote_chats() (main.py)
                        # uses for the same field from the polled list-chats
                        # response — pin is a pin-timestamp in real WhatsApp
                        # data, so any genuine value is always far above this,
                        # but keeping both call sites on the same threshold
                        # avoids the two ever disagreeing on a borderline value.
                        is_pinned = pin > 1_000_000
                    wx.CallAfter(self.main_window.on_chat_pin_update, jid, is_pinned)
        except Exception:
            logging.exception("[WebSocketClient] on_chats_update error")

    def on_presence_update(self, info):
        """
        Handle presence.update — online/typing/last-seen changes for contacts.

        WPPConnect wraps the Baileys payload as:
          {"data": {"id": "55XXX@s.whatsapp.net",
                    "presences": {"55XXX@s.whatsapp.net": {
                        "lastKnownPresence": "available"|"unavailable"|"composing"|...,
                        "lastSeen": <unix_ts>|null}}}}
        """
        try:
            if not isinstance(info, dict) or not self._belongs_to_this_session(info):
                return
            note_live = getattr(self.main_window, "_note_live_wpp_event", None)
            if note_live:
                note_live()
            data      = info.get("data", {})
            jid       = data.get("id", "")
            presences = data.get("presences", {})
            if not jid or not isinstance(presences, dict):
                return
            generation = getattr(self, "_presence_delivery_generation", 0)
            def deliver():
                if generation == getattr(self, "_presence_delivery_generation", 0):
                    self.main_window.on_presence_update(jid, presences)
            wx.CallAfter(deliver)
        except Exception:
            logging.exception("[WebSocketClient] on_presence_update error")

    def on_wpp_presence_changed(self, info):
        """
        Handle WPPConnect onpresencechanged event.
        Payload format matches PresenceChangeEvent from WPPConnect.
        """
        if not info or not isinstance(info, dict):
            return
        try:
            # Ignore presence events for other sessions (multi-session server).
            if not self._belongs_to_this_session(info):
                return
            # The id can be a string or a dict/object (Wid)
            raw_id = info.get("id")
            if isinstance(raw_id, dict):
                chat_jid = raw_id.get("_serialized", "")
            else:
                chat_jid = str(raw_id or "")

            if not chat_jid:
                return

            # WPPConnect's own `isGroup` flag has been observed false for a
            # real group event (id ending @g.us) right after a fresh pairing
            # — reported live as EVERY group's typing indicator showing
            # "Participante sem nome" for everyone, even after re-pairing
            # from scratch: with is_group wrongly False, this fell into the
            # single-chat branch below and keyed presences by the group's
            # own jid instead of by participant, which is exactly the shape
            # _resolve_jid_name() (main.py) already has a guard for — that
            # guard just means "no participant identified", not "not a
            # group". The @g.us suffix is authoritative and doesn't depend
            # on wa-js's own state being warmed up yet, so it's checked
            # first regardless of what isGroup says.
            is_group = chat_jid.endswith("@g.us") or bool(info.get("isGroup", False))
            
            # We want to format this into the presences dict that main.py expects:
            # presences: {participant_jid: {"lastKnownPresence": state, "lastSeen": timestamp}}
            presences = {}
            
            # Map state to expected values (available, unavailable, composing, recording).
            # Per WPPConnect's own PresenceEvent type, "state" is one of:
            # 'available' | 'composing' | 'recording' | 'unavailable'. Older/alternate
            # builds have been seen using "online"/"offline"/"typing" instead, so those
            # are normalised here too.
            def map_state(s):
                if not s:
                    return "unavailable"
                s = s.strip().lower()
                if s == "online":
                    return "available"
                if s == "offline":
                    return "unavailable"
                # WPPConnect/WhatsApp Web uses "typing" where Baileys uses "composing"
                if s == "typing":
                    return "composing"
                # Map WPPConnect recording_audio to recording
                if s == "recording_audio":
                    return "recording"
                if s not in ("available", "unavailable", "composing", "recording", "paused"):
                    # Unknown/unexpected chat-state value — log it so a real-world
                    # mismatch (e.g. a different literal used for audio recording)
                    # can be diagnosed from the logs instead of failing silently.
                    logging.warning("[WebSocketClient] Unrecognized presence state")
                return s

            # WA-JS t is Date.now() when emitting, NOT chatstate.t (last seen).
            timestamp = info.get("lastSeen")

            if is_group:
                participants = info.get("participants", [])
                if isinstance(participants, list):
                    for p in participants:
                        if not isinstance(p, dict):
                            continue
                        p_raw_id = p.get("id")
                        if isinstance(p_raw_id, dict):
                            p_jid = p_raw_id.get("_serialized", "")
                        else:
                            p_jid = str(p_raw_id or "")
                        if p_jid:
                            p_state = map_state(p.get("state"))
                            presences[p_jid] = {
                                "lastKnownPresence": p_state,
                            }
            else:
                # A partial private update is not an explicit transition to offline.
                state = map_state(info["state"]) if info.get("state") else ""
                presences[chat_jid] = {
                    "lastKnownPresence": state,
                    "isOnline": info.get("isOnline"),
                    "eventTimestamp": info.get("t"),
                }
                # WPP's isContact is !chatstate.deny, not address-book membership.
                # Unknown/missing fields cannot revoke an earlier denial.
                if info.get("isContact") is False or info.get("restricted") is True:
                    presences[chat_jid]["restricted"] = True
                elif info.get("isContact") is True or info.get("restricted") is False:
                    presences[chat_jid]["restricted"] = False
                elif "isContact" in info or "restricted" in info:
                    presences[chat_jid]["restricted"] = None
                if "lastSeen" in info:
                    presences[chat_jid]["lastSeen"] = timestamp
                if info.get("snapshotStatus") == "pending":
                    presences[chat_jid]["invalidated"] = True

            if presences:
                logging.info("[WebSocketClient] presence delivery: group=%s, entries=%s", is_group, len(presences))
                generation = getattr(self, "_presence_delivery_generation", 0)
                def deliver():
                    if generation == getattr(self, "_presence_delivery_generation", 0):
                        if not is_group and info.get("snapshotStatus") == "ready":
                            self.main_window.on_presence_update(chat_jid, presences, refresh_offline=False)
                        else:
                            self.main_window.on_presence_update(chat_jid, presences)
                wx.CallAfter(deliver)
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_presence_changed error")

    def on_contacts_update(self, info):
        """
        Handle contacts.update to keep contact names and pictures fresh.

        WPPConnect v2 emits this event with "data" being either a single
        contact dict or a list of contact dicts:
          {"remoteJid": ..., "pushName": ..., "profilePicUrl": ..., "instanceId": ...}
        New messages (1:1 and group) arrive via messages.upsert.
        """
        try:
            if not isinstance(info, dict) or not self._belongs_to_this_session(info):
                return
            data = info.get("data", [])
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list):
                return
            updated = False
            for contact in data:
                if not isinstance(contact, dict):
                    continue
                # Normalise @c.us → @s.whatsapp.net so the lookup matches the
                # contacts dict, which always stores entries under the modern
                # @s.whatsapp.net format.
                jid = self.main_window._normalize_jid(contact.get("remoteJid", ""))
                if not jid:
                    continue
                # The record may sit under the other form of a Brazilian number
                # (with or without the 9th digit): a second one created beside it
                # would shadow the saved name.
                contacts_by_jid = self.main_window.contacts
                key = find_contact_key(contacts_by_jid, jid)
                existing = contacts_by_jid.get(key) if key else None
                if existing is not None:
                    jid = key
                # Bridge @lid JIDs to their canonical phone JID before giving up.
                if existing is None and jid.endswith("@lid"):
                    phone_jid = getattr(self.main_window, "_lid_to_phone", {}).get(jid, "")
                    key = find_contact_key(contacts_by_jid, phone_jid) if phone_jid else ""
                    if key:
                        existing = contacts_by_jid[key]
                        jid = key
                if existing is None:
                    # Contact was absent from self.contacts (filtered out by
                    # get_remote_contacts because it had no pushName in the DB
                    # at sync time). If this event carries a name, create the
                    # entry now so future lookups can find it.
                    push = contact.get("pushName", "")
                    if push:
                        entry = {
                            "remoteJid": jid,
                            "pushName": push,
                            "profilePicUrl": contact.get("profilePicUrl") or "",
                            "type": "contact",
                        }
                        self.main_window.contacts[jid] = entry
                        updated = True
                        try:
                            self.main_window.db.upsert_contact(jid, entry)
                        except Exception:
                            pass
                    continue
                if contact.get("pushName"):
                    # Every address of the person at once, and `name` with it
                    # unless an address book names them (core/profile_names.py).
                    mw = self.main_window
                    phone = jid if jid.endswith("@s.whatsapp.net") else getattr(mw, "_lid_to_phone", {}).get(jid, "")
                    lid = jid if jid.endswith("@lid") else getattr(mw, "_phone_to_lid", {}).get(jid, "")
                    aliases = [jid, phone, phone.rsplit("@", 1)[0] + "@c.us" if phone else "", lid]
                    stamps = getattr(mw, "_pushname_stamps", None)
                    if stamps is None:
                        stamps = mw._pushname_stamps = {}
                    if apply_profile_name(
                            mw.contacts, getattr(mw, "_presence_pushname_map", {}), stamps,
                            aliases, contact["pushName"], time.time(), authoritative=True,
                            chats=getattr(mw, "chats", None)):
                        updated = True
                        repaint = getattr(mw, "_repaint_rows_for_name_change", None)
                        if repaint is not None:
                            repaint(aliases)
                        for alias in aliases:
                            if alias in mw.contacts and alias != jid and hasattr(mw, "db"):
                                try:
                                    mw.db.upsert_contact(alias, mw.contacts[alias])
                                except Exception:
                                    pass
                if contact.get("profilePicUrl") and contact["profilePicUrl"] != existing.get("profilePicUrl"):
                    existing["profilePicUrl"] = contact["profilePicUrl"]
                    updated = True
                if updated and hasattr(self.main_window, "db"):
                    try:
                        self.main_window.db.upsert_contact(jid, existing)
                    except Exception:
                        pass
            if updated:
                # Refresh conversation names shown in the UI (debounced —
                # contacts.update can fire in bursts for many contacts at once)
                wx.CallAfter(self.main_window._schedule_set_chats)
        except Exception:
            logging.exception("[WebSocketClient] on_contacts_update error")

    # ── WPPConnect Event Handlers ─────────────────────────────────────────────

    def on_wpp_qrcode(self, data):
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            # WPPConnect emits: {"data": "data:image/png;base64,...", "session": "..."}
            # Ignore events for other sessions (multi-session server scenario,
            # same guard already used in on_wpp_session_logged/on_wpp_status_
            # find below) — observed live: /close-session answered 200 for a
            # stale token, but the old session's Puppeteer browser/QR-polling
            # loop kept running for many more minutes regardless, still
            # emitting fresh qrCode events the whole time. Without this check
            # those reached the SAME on_qrcode_update() the real,
            # already-paired session's own events do, re-triggering the QR
            # dialog (and, once its widgets were destroyed when the user
            # actually finished pairing, an unhandled "wrapped C/C++ object
            # ... has been deleted" RuntimeError on every single stale event
            # after that) long after pairing had genuinely succeeded.
            session = data.get("session", "")
            if session and session != self.instance_name:
                return
            qrcode_base64 = data.get("data")
            if qrcode_base64:
                self.on_qrcode_update({
                    "data": {
                        "qrcode": {
                            "base64": qrcode_base64
                        }
                    }
                })
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_qrcode error")

    def on_wpp_session_logged(self, data):
        try:
            if not isinstance(data, dict):
                return
            status = data.get("status", False)
            session = data.get("session", "")

            # Ignore events for other sessions (multi-session server scenario)
            if session and session != self.instance_name:
                return

            # Notify the connection state immediately (non-blocking).
            self.on_connection_update({
                "data": {
                    "state": "open" if status else "close"
                }
            })

            if status:
                # Fetch host-device JID and raise WA file limits on a background
                # thread so we don't block the Socket.IO event loop.
                threading.Thread(target=self._fetch_host_device_jid, daemon=True, name="websocket_client-fetch_host_device_jid").start()
                threading.Thread(target=self._set_wpp_limits, daemon=True, name="websocket_client-set_wpp_limits").start()
                # WPPConnect does not emit messages.set; trigger sync here instead,
                # using the same guards as on_messages_set to prevent double-sync.
                self.on_messages_set({})
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_session_logged error")

    def _fetch_host_device_jid(self):
        try:
            url = f"{self.main_window.wpp_server}:{self.main_window.wpp_port}/api/{self.main_window.token}/host-device"
            headers = {
                "Authorization": f"Bearer {self.main_window.token}",
                "Content-Type": "application/json",
            }
            res = api_get(url, headers=headers, timeout=5)
            if res.status_code in (200, 201):
                res_data = res.json()
                resp = res_data.get("response", res_data)
                phone_obj = resp.get("phoneNumber", {}) if isinstance(resp, dict) else {}
                wuid = ""
                if isinstance(phone_obj, dict):
                    wuid = phone_obj.get("_serialized", "")
                elif isinstance(phone_obj, str):
                    wuid = phone_obj
                if not wuid and isinstance(resp, dict):
                    wid = resp.get("wid")
                    wuid = wid.get("_serialized", "") if isinstance(wid, dict) else ""
                if wuid:
                    self.main_window.my_jid = wuid
                    wx.CallAfter(self.main_window.resolve_self_lid)
        except Exception:
            logging.exception("[WebSocketClient] Failed to fetch host device JID")

    def _set_wpp_limits(self):
        """Raise WhatsApp Web's effective document file-size limit to 1 GB.

        WA-JS 4.6 marks maxMediaSize as deprecated and its implementation is
        a no-op that rejects values above 70 MB. Media limits now come from
        WhatsApp's MediaGatingUtils, so only maxFileSize remains meaningful.
        """
        mw = self.main_window
        url = f"{mw.wpp_server}:{mw.wpp_port}/api/{mw.token}/set-limit"
        headers = {
            "Authorization": f"Bearer {mw.token}",
            "Content-Type": "application/json",
        }
        try:
            api_post(
                url,
                # 2 GB: WhatsApp's document ceiling, the highest of the
                # per-type limits WinZapp enforces (photos/videos/audio stay at
                # 1 GB, gated in ConversationsPanel._on_send_attachment() and
                # MainWindow.send_media_attachment()). This is one flat cap for
                # everything, so it has to be the largest of them or a document
                # between 1 and 2 GB is refused here instead.
                json={"type": "maxFileSize", "value": 2 * 1024 * 1024 * 1024},
                headers=headers,
                timeout=10,
            )
        except Exception:
            pass

    def on_wpp_status_find(self, data):
        try:
            if not isinstance(data, dict):
                return
            status = data.get("status")
            session = data.get("session")
            logging.info(f"[WebSocketClient] Received status-find: {status}, session: {session}")
            
            # If session is provided in the payload, ignore it if it is not ours
            if session and session != self.instance_name:
                return
                
            if status in ("disconnectedMobile", "notLogged", "UNPAIRED", "UNPAIRED_IDLE"):
                # Handle permanent WhatsApp logout / disconnection.
                # Only trigger if we were previously fully connected (preventing startup false positives).
                if self.main_window._self_inflicted_teardown_expected():
                    # Same self-inflicted-close reasoning as on_connection_update's
                    # "close" branch: never treat this as a real unlink while we
                    # are the ones tearing the session down, whether that's a
                    # full app shutdown or a WPPConnect Server auto-update.
                    pass
                elif self.main_window._wa_connected and self.main_window.settings.get("privateinfo", {}).get("paired"):
                    wx.CallAfter(self._handle_logout)
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_status_find error")

    def on_wpp_phone_code(self, data):
        """Handle the 'phoneCode' Socket.IO event emitted by WPPConnect Server.

        WPPConnect does NOT return the pairing code in the HTTP response of
        /start-session — it emits it asynchronously via Socket.IO.  We store
        the code and set a threading.Event so that on_continue() in connect.py
        can unblock its wait loop and immediately show the pairing dialog.
        """
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            # Same stale-session guard as on_wpp_qrcode — a closed-but-still-
            # running session could otherwise keep feeding a rotated pairing
            # code into a dialog for an account that already finished
            # pairing through a different, current session.
            session = data.get("session", "")
            if session and session != self.instance_name:
                return
            code = data.get("data") or data.get("phoneCode") or ""
            if code:
                # Diagnostic: WPPConnect only emits this event when WhatsApp
                # Web itself fires its internal conn.auth_code_change (see
                # host.layer.js) — there's no client-side timer forcing this.
                # Logged with the previous value + a timestamp so a real
                # pairing session's log file can show definitively whether
                # consecutive events really carry different codes (WhatsApp
                # genuinely rotating it) or the same one repeated (which
                # would point to a bug — none found by reading the code, but
                # worth being able to confirm from a real run instead of
                # just trusting that reading).
                logging.info(
                    "[WebSocketClient] phoneCode event: new=%s previous=%s at %s",
                    code, self._phone_code_value, time.strftime("%H:%M:%S"),
                )
                self._phone_code_value = str(code)
                self._phone_code_event.set()
                # WPPConnect requests a fresh pairing code whenever WhatsApp
                # rotates the auth ref, invalidating the previous one. Refresh
                # the pairing dialog (if open) so the user never types a stale
                # code.
                if self.connect:
                    wx.CallAfter(self.connect.update_pairing_code, str(code))
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_phone_code error")

    def on_wpp_phone_code_error(self, data):
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            name = str(data.get("name") or "Error")
            message = str(data.get("message") or "")
            detail = name if (not message or message == name) else f"{name}: {message}"
            self._phone_code_error = detail
            self._phone_code_rate_limited = phone_code_error_is_rate_limit(data)
            attempt = data.get("attempt")
            retry_in = data.get("retryInSeconds")
            if attempt and retry_in:
                logging.warning(
                    "[WebSocketClient] pairing-code request failed: %s "
                    "(attempt %s, next retry in %ss)", detail, attempt, retry_in,
                )
            else:
                logging.warning(
                    "[WebSocketClient] pairing-code request failed: %s", detail
                )
            stack = data.get("stack")
            if stack:
                logging.warning(
                    "[WebSocketClient] pairing-code failure stack: %s", stack
                )
            details = data.get("details")
            if details:
                logging.warning(
                    "[WebSocketClient] pairing-code failure details: %r", details
                )
            # Before any code was shown the connect dialog is blocked in its
            # 90 s phoneCode wait, and it only reads _phone_code_error after
            # that wait. host.layer.js gives up on a rate limit instead of
            # retrying, so no code can follow it: end the wait now, and the
            # dialog says WhatsApp refused instead of sitting on "connecting".
            # Other failures still wait — host.layer.js retries those itself.
            if (not self._phone_code_value
                    and self._phone_code_rate_limited
                    and not self._phone_code_event.is_set()):
                self._phone_code_event.set()
            if name in ("LinkCodeExpired", "LinkCodeRefreshFailed"):
                # The quota verdict is read here, not inside the announcement:
                # CallAfter runs on the wx thread whenever it gets there, and
                # `_phone_code_rate_limited` is a single slot a later event
                # would already have overwritten by then.
                wx.CallAfter(
                    self._announce_pairing_code_expired,
                    self._phone_code_rate_limited,
                )
            elif name == "PairingNotCompleted":
                wx.CallAfter(self._announce_pairing_not_completed)
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_phone_code_error error")

    def on_wpp_pairing_accepted(self, data):
        """The phone accepted this session's pairing and WhatsApp Web confirmed
        the login (statusFind qrReadSuccess). `paired` is only set on
        session-logged, which can come much later or not at all; until then a
        relaunch read the session as an unfinished pairing and discarded a
        device the phone lists as linked (macOS report, 2026-11-24).
        Recorded per session, so it speaks only for the token it names —
        see connect.pairing_was_accepted()."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            session = str(data.get("session") or "")
            if not session:
                return
            pi = self.main_window.settings.setdefault("privateinfo", {})
            if pi.get("link_accepted_session") != session:
                pi["link_accepted_session"] = session
                self.main_window.save_settings()
            logging.info("[WebSocketClient] pairing accepted by the phone for this session.")
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_pairing_accepted error")

    def _announce_pairing_not_completed(self):
        """host.layer.js gave up on a pairing after the phone answered it: the
        login was never confirmed, or WhatsApp Web never connected after it
        (wppconnect_pairing_completion_patch.py). Only `session-logged` closes
        the pairing dialog, so without this it went on saying "Enter the
        pairing code" for good (macOS report, 2026-11-24). Same rules as
        _announce_pairing_code_expired(): only while the dialog is up, on the
        wx thread."""
        try:
            if not self.main_window._is_pairing_dialog_active():
                return
            self.main_window.error_sound.play()
            self.main_window.speak_output.output(self.i18n.t("pairing_failed_msg"))
        except Exception:
            logging.exception(
                "[WebSocketClient] Failed to announce the unfinished pairing."
            )

    def _announce_pairing_code_expired(self, rate_limited: bool = False):
        """Say out loud that the code on the pairing dialog is dead.

        Everything else this handler does is a log entry, and until now that
        was the whole of it: `_phone_code_error` is read only by connect.py's
        90 s phoneCode wait, which has long since returned by the time the
        pairing dialog is on screen. Both names routed here can *only* arrive
        after it — on wppconnect 2.3.2 wa-js re-mints on its own 195 s timer
        and stops after five refreshes, so an attended dialog gets roughly six
        codes over ~19.5 minutes and then `LinkCodeExpired`. Left in the log,
        the dialog goes on showing the last, now-dead code and reading it back
        exactly as before: the user types it, WhatsApp refuses, they cancel and
        retry, and the retry mints a fresh session and another six codes —
        the anti-abuse loop update_pairing_code()'s own docstring describes.

        `LinkCodeRefreshFailed` is that same ending reached sooner, which is
        why it is announced too rather than left as the log line it used to be.
        wa-js clears the 195 s timer before minting and only re-arms it from a
        successful mint, so a refresh that fails ends the stream then and there
        — no timer, no code, the rejection swallowed by its own caller, and
        `conn.link_code_expired` unreachable unless WhatsApp Web itself pushes
        `refresh_alt_linking_code`, which is not something to wait on. The user
        is left with a code wa-js already discarded, at t+195 s rather than
        ~19.5 minutes: the unannounced case stranded them earlier than the
        announced one. The name is minted by the host.layer.js hook, which is
        the only side that knows whether a code was ever on screen — a *first*
        mint failing reports `LinkCodeError` instead and stays silent here,
        since loginByCode()'s own retry ladder and the 90 s wait already own
        that case.

        Keyed on `_is_pairing_dialog_active()`, which asks about
        `connection_dial` rather than `pairing_dial`: a user who cancelled the
        code sub-dialog but is still on the method chooser hears "cancel and
        try again" for a code they already walked away from. Accepted rather
        than narrowed — it is accurate about the attempt they just made, and
        the alternative (a second signal for "the code widget is up") buys a
        few seconds of silence at the cost of another two-signal rule to keep
        in step.

        `rate_limited` splits off the one ending where "cancel and try again"
        is the wrong advice. WhatsApp refusing on quota grounds is reachable
        here — every manual retry mints a fresh session and up to six codes,
        and 10 codes in 12 minutes was enough to earn IQErrorRateOverlimit —
        and telling the user to retry immediately is precisely what keeps the
        quota spent. connect.py's `_on_pairing_code_error()` already reached
        that conclusion for the first mint; this is the same conclusion on the
        channel that carries every *later* failure, i.e. the one the 90 s
        phoneCode wait can no longer report on.

        Runs on the wx thread via CallAfter: _is_pairing_dialog_active() reads
        the dialog's own IsShown(), and Socket.IO delivers this on its thread.
        """
        try:
            if not self.main_window._is_pairing_dialog_active():
                return
            if rate_limited:
                text = self.i18n.t("pairing_code_rate_limited").format(
                    app_name=self.main_window.app_name,
                )
            else:
                text = self.i18n.t("pairing_code_expired")
            self.main_window.error_sound.play()
            self.main_window.speak_output.output(text)
        except Exception:
            logging.exception(
                "[WebSocketClient] Failed to announce the expired pairing code."
            )

    def _belongs_to_this_session(self, info) -> bool:
        if not isinstance(info, dict):
            return True
        sess = info.get("session") or info.get("sessionName") or info.get("instanceName")
        # received-message shape: {response: message} where the server sets
        # message.session = client.session *inside* the response object. Look
        # there too so the guard works even if the top level ever lacks it.
        if not sess:
            resp = info.get("response")
            if isinstance(resp, dict):
                sess = resp.get("session")
        if not sess:
            return True
        sess_clean = str(sess).split(":")[0]
        if not self.instance_name:
            # No identity yet (first pairing): accept everything rather than
            # deadlocking the flow on events whose session we cannot know.
            return True
        if sess_clean != self.instance_name:
            logging.info("[WebSocketClient] Ignored event for session '%s' (this client is '%s')", sess_clean, self.instance_name)
            return False
        return True

    def on_wpp_message_received(self, data):
        try:
            # Unconditional breadcrumb, logged before any filtering below —
            # reported live: a message shows up in the chat list (unread
            # count bumped) with no toast/sound/local notification at all,
            # only surfacing minutes later once a periodic get_remote_chats()
            # poll catches the stale unread count. This method previously
            # logged nothing on its normal path, so there was no way to tell
            # "the received-message Socket.IO event never arrived at all"
            # apart from "it arrived and was silently filtered somewhere in
            # here" after the fact — both looked identical: nothing in
            # log.log. This line alone answers that: its absence around the
            # time a message went missing means the event never reached this
            # handler in the first place (a WPPConnect/Baileys-side delivery
            # gap, not a WinZapp bug in this file); its presence, combined
            # with which of the checks below actually returns early, pins
            # down exactly where the drop happened instead.
            is_dict = isinstance(data, dict)
            session_ok = is_dict and self._belongs_to_this_session(data)
            has_response = is_dict and bool(data.get("response"))
            logging.info(
                "[WebSocketClient] received-message event: session_ok=%s has_response=%s",
                session_ok, has_response,
            )
            if not session_ok:
                return
            wpp_msg = data.get("response")
            if not isinstance(wpp_msg, dict) or not wpp_msg:
                return
            normalized = self._normalize_wpp_message(wpp_msg)
            if not isinstance(normalized, dict):
                return
            note_live = getattr(self.main_window, "_note_live_wpp_event", None)
            if note_live:
                note_live()
            # When this message reached WinZapp, so on_new_message() can say how
            # much of the delay before the screen reader speaks was its own.
            # Kept out of the stored record by prune_message_record()'s caller
            # popping it at the notification point.
            normalized["_arrived_at"] = time.monotonic()
            self.on_messages_upsert({"data": normalized})
        except Exception:
            # A message is dropped entirely if this raises — log the full
            # traceback (not just str(e)) so a future normalization bug is
            # diagnosable from the logs instead of a message just vanishing
            # with no trace of why.
            logging.exception("[WebSocketClient] on_wpp_message_received error")

    def on_media_upload_progress(self, data):
        """Upload progress from inside WhatsApp Web.

        `progress` is a real fraction when the build exposes one and None
        otherwise; `stage` is WhatsApp's own lifecycle label. Both are
        forwarded and the panel decides — see update_media_upload_progress().
        Rejecting an event for having no number is what made this feature
        inert: nothing on a current build ever carries one.
        """
        if not isinstance(data, dict) or not self._belongs_to_this_session(data):
            return
        upload_id = str(data.get("uploadId") or "")
        if not upload_id:
            return
        progress = None
        try:
            raw = data.get("progress")
            if raw is not None:
                value = float(raw)
                if 0 <= value <= 1:
                    progress = value
        except (TypeError, ValueError):
            progress = None
        stage = data.get("stage")
        stage = str(stage) if stage else ""
        if progress is None and not stage:
            return
        logging.info(
            "[media-progress] upload %s stage=%s progress=%s",
            upload_id[:12], stage or "-",
            f"{progress:.2f}" if progress is not None else "-",
        )
        wx.CallAfter(self.main_window.on_media_upload_progress,
                     upload_id, progress, stage)

    def on_media_download_progress(self, data):
        """Bytes actually arriving from WhatsApp's CDN, counted server-side.

        The old gauge watched the localhost hop instead, which only begins
        once the whole file has already been fetched and decrypted — so it
        showed 0% for the entire real wait and then jumped. This is the wait.
        """
        if not isinstance(data, dict) or not self._belongs_to_this_session(data):
            return
        progress_id = str(data.get("progressId") or "")
        if not progress_id:
            return
        try:
            progress = float(data.get("progress"))
        except (TypeError, ValueError):
            return
        if not 0 <= progress <= 1:
            return
        wx.CallAfter(self.main_window.on_media_download_progress,
                     progress_id, progress)

    def on_announcement_replies(self, data):
        """A community announcement's reply count changed (announcementReplyBridge.ts)."""
        try:
            if not self._belongs_to_this_session(data):
                return
            preview = parse_reply_preview_event(data)
            if preview is not None:
                wx.CallAfter(self.main_window.on_announcement_reply_preview, preview)
                return
            event = parse_reply_count_event(data)
            if event is not None:
                wx.CallAfter(self.main_window.on_announcement_reply_count, event)
        except Exception:
            logging.exception("[WebSocketClient] announcement-replies failed")

    def on_channels_changed(self, data):
        """A followed channel was followed, left, muted or changed role, here
        or on another device (channelsWatchBridge.ts; channel_events.py on
        Neonize): the open Channels window reads its list again."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            if not str(data.get("id") or "").endswith("@newsletter"):
                return
            wx.CallAfter(self._channels_changed_on_ui, str(data["id"]))
        except Exception:
            logging.exception("[WebSocketClient] channels-changed failed")

    def on_offline_sync(self, data):
        """WhatsApp announced, or finished, the delivery of what it kept while
        this device was away (neonize_bridge/offline_sync.py; WPPConnect has no
        such event): the chat list is held meanwhile (main_window/backlog_flood.py)."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            state = data.get("state")
            messages = data.get("messages", 0)
            if state not in ("started", "completed"):
                return
            if isinstance(messages, bool) or not isinstance(messages, int):
                messages = 0
            from main_window.backlog_flood import note_offline_sync
            wx.CallAfter(note_offline_sync, self.main_window, state, messages)
        except Exception:
            logging.exception("[WebSocketClient] offline-sync failed")

    def on_event_changed(self, data):
        """An answer to a WhatsApp event arrived, or the event was edited or
        canceled (eventsWatchBridge.ts; neonize_bridge/events.py)."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            message_id, kind = data.get("id"), data.get("kind")
            if (not isinstance(message_id, str) or not message_id or len(message_id) > 64
                    or kind not in ("responses", "edited")):
                return
            panel = getattr(self.main_window, "conversations_panel", None)
            if panel is not None:
                wx.CallAfter(panel.on_event_changed, message_id, kind)
        except Exception:
            logging.exception("[WebSocketClient] event-changed failed")

    def on_chat_cleared(self, data):
        """A chat was cleared on another device (core/remote_chat_clear.py)."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            parsed = chat_cleared_payload(data)
            if parsed is None:
                return
            wx.CallAfter(apply_remote_clear, self.main_window, *parsed)
        except Exception:
            logging.exception("[WebSocketClient] chat-cleared failed")

    def on_call_participants(self, data):
        """Who is connected to a group call changed (callParticipantsBridge.ts;
        call_media.report_rosters on Neonize): the whole connected list."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            call_id, connected = data.get("callId"), data.get("connected")
            if (not isinstance(call_id, str) or not call_id or not isinstance(connected, list)
                    or len(connected) > 1024 or not all(isinstance(j, str) for j in connected)):
                return
            wx.CallAfter(self.main_window.on_call_participants, call_id, list(connected))
        except Exception:
            logging.exception("[WebSocketClient] call-participants failed")

    def _channels_changed_on_ui(self, channel_id=""):
        # the Channels panel reads its list again when shown; while it is on
        # screen, at once (ui/dialogs/channels.py)
        panel = getattr(self.main_window, "channels_panel", None)
        if panel is not None and panel.IsShown():
            panel.on_channels_changed()
        people = getattr(self.main_window, "_channel_people_dialog", None)
        if people is not None:
            people.on_channels_changed(channel_id)

    def on_wpp_label_update(self, data):
        from core.remote_label_updates import on_label_update
        on_label_update(self, data)

    def on_wpp_reaction(self, data):
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            payload = data.get("response") if isinstance(data.get("response"), dict) else data
            emoji = (payload.get("reactionText") or payload.get("text") or "").strip()
            target_serialized = payload.get("msgId")
            if isinstance(target_serialized, dict):
                target_serialized = target_serialized.get("_serialized", "")
            reaction_serialized = payload.get("id")
            if isinstance(reaction_serialized, dict):
                reaction_serialized = reaction_serialized.get("_serialized", "")
            if not target_serialized:
                return

            def _split(serialized):
                parts = str(serialized).split("_")
                from_me = parts[0] == "true"
                chat = self._clean_jid(parts[1]) if len(parts) > 1 else ""
                clean_id = parts[2] if len(parts) > 2 else (parts[-1] if parts else "")
                participant = self._clean_jid(parts[3]) if len(parts) > 3 else ""
                return from_me, chat, clean_id, participant

            target_from_me, chat_jid, target_id, _ = _split(target_serialized)
            reactor_from_me, r_chat, reaction_id, reactor_participant = _split(
                reaction_serialized or ""
            )
            if not chat_jid:
                chat_jid = r_chat

            normalized = {
                "key": {
                    "remoteJid": chat_jid,
                    "fromMe": reactor_from_me,
                    "id": reaction_id,
                },
                "pushName": "",
                "message": {
                    "reactionMessage": {
                        "text": emoji,
                        "key": {
                            "id": target_id,
                            "fromMe": target_from_me,
                            "remoteJid": chat_jid,
                        },
                    }
                },
                "messageType": "reactionMessage",
                "messageTimestamp": (payload.get("timestamp") // 1000 if (payload.get("timestamp") or 0) > 1_000_000_000_000 else (payload.get("timestamp") or int(time.time()))),
            }
            if reactor_participant:
                normalized["key"]["participant"] = reactor_participant
            if reactor_from_me and self._consume_own_reaction_echo(normalized):
                return
            wx.CallAfter(self.main_window.on_new_message, normalized)
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_reaction error")

    @staticmethod
    def _call_timestamp_seconds(value):
        """Normalize WhatsApp call timestamps to epoch seconds.

        The public IncomingCall contract uses seconds, but internal CallStore
        models and custom bridges may expose milliseconds or microseconds.
        Invalid/relative values intentionally become zero so they cannot be
        mistaken for a trustworthy session-age signal.
        """
        if isinstance(value, bool):
            return 0
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return 0
        if numeric >= 1_000_000_000_000_000:
            numeric /= 1_000_000
        elif numeric >= 1_000_000_000_000:
            numeric /= 1_000
        if numeric < 1_000_000_000:
            return 0
        return int(numeric)

    def on_wpp_incoming_call(self, data):
        """Forward WPPConnect call lifecycle events to the wx main thread."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            payload = data.get("data") if isinstance(data.get("data"), dict) else data
            call_timestamp = self._call_timestamp_seconds(
                payload.get("timestamp")
                or payload.get("offerTime")
                or payload.get("t")
                or payload.get("startTime")
            )
            observed_at = self._call_timestamp_seconds(payload.get("observedAt"))
            normalized = {
                "event": str(payload.get("event") or payload.get("status") or "offer"),
                "state": str(payload.get("state") or ""),
                "id": str(payload.get("id") or ""),
                "peerJid": self._clean_jid(
                    payload.get("peerJid") or payload.get("sender") or payload.get("from")
                ),
                "groupJid": self._clean_jid(payload.get("groupJid")),
                "isVideo": bool(payload.get("isVideo", False)),
                "isGroup": bool(payload.get("isGroup", False)),
                "timestamp": call_timestamp,
                "observedAt": observed_at,
                "receivedWhileOffline": bool(
                    payload.get("offerReceivedWhileOffline", False)
                ),
            }
            if payload.get("isMultiparty") is True:
                normalized["isMultiparty"] = True
            if not normalized["id"] and not normalized["peerJid"]:
                logging.warning("[WebSocketClient] incomingcall without id or peer: %r", data)
                return
            logging.info("[WebSocketClient] incomingcall event: %r", normalized)
            wx.CallAfter(self.main_window.on_incoming_call_event, normalized)
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_incoming_call error")

    def on_wpp_call_state(self, data):
        """Forward the complete WhatsApp call lifecycle to MainWindow."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            payload = data.get("data") or data
            if not isinstance(payload, dict):
                return
            normalized = dict(payload)
            normalized["id"] = str(normalized.get("id") or "")
            # One canonical key, not two: leaving `peer_jid` beside `peerJid`
            # gives every consumer downstream a second place to read the peer
            # from, and they will not stay in step.
            normalized["peerJid"] = str(
                normalized.get("peerJid") or normalized.pop("peer_jid", "") or ""
            )
            normalized.pop("peer_jid", None)
            normalized["state"] = str(normalized.get("state") or "").upper()
            normalized["event"] = str(normalized.get("event") or "state").lower()
            normalized["outgoing"] = bool(normalized.get("outgoing", False))
            normalized["isVideo"] = bool(normalized.get("isVideo", False))
            normalized["isGroup"] = bool(normalized.get("isGroup", False))
            wx.CallAfter(self.main_window.on_voice_call_state_event, normalized)
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_call_state error")

    def on_wpp_call_media(self, data):
        """Forward the page's media-health sample of the active call."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            payload = data.get("data") or data
            if isinstance(payload, dict):
                wx.CallAfter(self.main_window.on_call_media_sample, dict(payload))
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_call_media error")

    def send_call_microphone_audio(self, pcm: bytes):
        """Send a Python-captured PCM frame to the page call bridge."""
        if not pcm:
            return
        epoch = (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch')
        if getattr(self, '_mic_owner_epoch', None) != epoch or not getattr(self, '_mic_stream_epoch', None):
            self._mic_owner_epoch = epoch
            self._mic_stream_epoch = next_stream_epoch()
        try:
            # Keep the remote media transport JSON-safe.  Sending raw Socket.IO
            # binary here is not stable across polling/websocket upgrades and
            # python-socketio versions (it can arrive in Node as an
            # ArrayBuffer/placeholder and be discarded by the bridge).  The
            # bridge already accepts base64 and this also makes the payload
            # observable and reproducible across local/remote deployments.
            self.sio.emit(
                "call:audio:mic",
                {
                    "session": self.instance_name,
                    **media_fields(epoch, self._mic_stream_epoch),
                    "encoding": "base64",
                    "sampleRate": 48000,
                    "pcm": base64.b64encode(bytes(pcm)).decode("ascii"),
                },
            )
        except Exception:
            logging.exception("[WebSocketClient] failed to emit call microphone audio")

    def stop_call_audio_stream(self):
        """Tell the page call bridge to drop buffered microphone frames."""
        try:
            self.sio.emit("call:audio:stop", {"session": self.instance_name,
                **media_fields(getattr(self, '_mic_owner_epoch', ''), getattr(self, '_mic_stream_epoch', None))})
            self._mic_stream_epoch = None
        except Exception:
            logging.debug(
                "[WebSocketClient] failed to emit call audio stop", exc_info=True
            )

    def on_call_audio_remote(self, data):
        """Forward remote WebRTC PCM from the page bridge to MainWindow."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            expected = (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch')
            if not accepts_media_epoch(expected, data):
                # Counted, not spoken: a call whose remote audio is all dropped
                # here is silent for the user and left no trace (issue #875).
                # Per call: a new call's frames carry a new epoch, so its drops
                # are counted from one and logged again.
                tag = data.get('mediaEpoch')
                if getattr(self, "_call_remote_audio_drop_tag", None) != tag:
                    self._call_remote_audio_drop_tag = tag
                    self._call_remote_audio_epoch_drops = 0
                dropped = getattr(self, "_call_remote_audio_epoch_drops", 0) + 1
                self._call_remote_audio_epoch_drops = dropped
                if dropped in (1, 50, 500):
                    logging.warning(
                        "[call_audio] remote audio dropped by media epoch (%d in this call): "
                        "client_bound=%s frame_tagged=%s",
                        dropped, bool(expected), 'mediaEpoch' in data)
                return
            frame = decode_remote_audio(data)
            if frame is None:
                return
            handler = getattr(self.main_window, "on_call_remote_audio", None)
            if handler is not None:
                frame.deliver_to(handler)
        except Exception:
            logging.exception("[WebSocketClient] on_call_audio_remote error")

    def send_call_camera_frame(self, jpeg: bytes, epoch: int | None = None, *, media_epoch=None):
        if not jpeg or len(jpeg) > 256_000:
            return
        payload = {
            "session": self.instance_name,
            **media_fields(media_epoch if media_epoch is not None else
                           (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch')),
            "jpeg": base64.b64encode(jpeg).decode("ascii"),
        }
        if epoch is not None:
            payload["epoch"] = int(epoch)
        self.sio.emit("call:video:camera", payload)

    def send_call_camera_stop(self, epoch: int | None = None, native: bool = False, *, media_epoch=None):
        """Tell the page to stop transmitting local video.

        Stopping the ffmpeg capture on this side is not enough: the page draws
        our frames onto a canvas and hands WhatsApp a captureStream() of it,
        which keeps emitting whatever the canvas last held at 10 fps. Without
        this the peer went on seeing a frozen picture of the user for the rest
        of the call -- and into the next one -- while WinZapp announced that
        video was off.
        """
        try:
            payload = {"session": self.instance_name,
                       **media_fields(media_epoch if media_epoch is not None else
                                      (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch'))}
            if epoch is not None:
                payload["epoch"] = int(epoch)
            if native:
                # The USER turned video off: WhatsApp's own engine is told too,
                # through the same toggle as its camera button. Teardown stops
                # (call ended, capture discarded) only blank the page.
                payload["native"] = True
            self.sio.emit("call:video:camera:stop", payload)
        except Exception:
            logging.debug("[call_video] could not emit call:video:camera:stop", exc_info=True)

    def send_call_camera_start(self, epoch: int | None = None, *, media_epoch=None):
        """Tell the page the user turned video back on.

        WhatsApp Web transmits our camera through its own call engine, which
        treated the camera as off once the picture went black and never came
        back by itself. The page answers this with the engine's own camera
        toggle (setCallVideoMute(false)), the one WhatsApp's UI button uses.
        """
        try:
            payload = {"session": self.instance_name,
                **media_fields(media_epoch if media_epoch is not None else
                               (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch'))}
            if epoch is not None:
                payload['epoch'] = int(epoch)
            self.sio.emit("call:video:camera:start", payload)
        except Exception:
            logging.debug("[call_video] could not emit call:video:camera:start", exc_info=True)

    def on_call_video_remote(self, data):
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            expected = (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch')
            if not accepts_media_epoch(expected, data):
                return
            jpeg = _socketio_binary_to_bytes(data.get("jpeg"))
            if jpeg and len(jpeg) <= 256_000:
                self._call_remote_video_frames_received += 1
                if (
                    self._call_remote_video_frames_received == 1
                    or self._call_remote_video_frames_received % 100 == 0
                ):
                    logging.info(
                        "[WebSocketClient] remote-video-received count=%s",
                        self._call_remote_video_frames_received,
                    )
                handler = getattr(self.main_window, "on_call_remote_video", None)
                if handler is not None:
                    if 'mediaEpoch' in data:
                        handler(jpeg, media_epoch=data['mediaEpoch'])
                    else:
                        handler(jpeg)
        except Exception:
            logging.exception("[WebSocketClient] on_call_video_remote error")

    def on_call_video_remote_stopped(self, data):
        """The other side turned its camera off (Neonize): clear the last frame."""
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            expected = (getattr(self.main_window, '_active_voice_call', None) or {}).get('media_epoch')
            if not accepts_media_epoch(expected, data):
                return
            handler = getattr(self.main_window, "on_call_remote_video_stopped", None)
            if handler is not None:
                handler()
        except Exception:
            logging.exception("[WebSocketClient] on_call_video_remote_stopped error")

    def on_wpp_ack(self, data):
        try:
            if not isinstance(data, dict) or not self._belongs_to_this_session(data):
                return
            note_live = getattr(self.main_window, "_note_live_wpp_event", None)
            if note_live:
                note_live()
            wpp_ack = data.get("ack")
            status = ack_to_status(wpp_ack)
            if status is None:
                logging.warning("[WebSocketClient] on_wpp_ack: unrecognised ack %r — "
                                "leaving the message status untouched", wpp_ack)
                return
            msg_id = data.get("id", {}).get("_serialized") if isinstance(data.get("id"), dict) else data.get("id")
            parts = msg_id.split("_") if msg_id else []
            clean_id = parts[2] if len(parts) > 2 else (parts[-1] if parts else msg_id)
            if not clean_id:
                logging.warning("[WebSocketClient] on_wpp_ack: ack %r with no usable message id "
                                "(raw id=%r) — dropping", wpp_ack, data.get("id"))
                return

            remote_jid = data.get("to")
            if not remote_jid and isinstance(data.get("id"), dict):
                remote_jid = data.get("id", {}).get("remote")
            if not remote_jid and len(parts) > 1:
                remote_jid = parts[1]
            if remote_jid:
                remote_jid = self._clean_jid(remote_jid)

            self.on_messages_update({
                "data": {
                    "key": {
                        "id": clean_id,
                        "remoteJid": remote_jid or "",
                        "fromMe": True
                    },
                    "update": {
                        "status": status
                    }
                }
            })
        except Exception:
            logging.exception("[WebSocketClient] on_wpp_ack error")

    def _normalize_wpp_message(self, wpp_msg):
        # Everything below reads this payload with .get()/defaults, which is
        # the only way to survive WhatsApp Web — but it also means a field that
        # stops arriving looks exactly like one that was never set. Checked
        # here, on the way in, so the log names the field instead of leaving a
        # symptom to be diagnosed three layers away. Observation only: the
        # payload is returned untouched and nothing below changes behaviour.
        observe_payload([wpp_msg], "get-messages", where="wpp message")
        from core.business_message_content import prepare_business_message
        wpp_msg = prepare_business_message(wpp_msg)
        msg_id = wpp_msg.get("id")
        if isinstance(msg_id, dict):
            msg_id = msg_id.get("_serialized", "")
        elif not isinstance(msg_id, str):
            msg_id = ""

        parts = msg_id.split("_") if msg_id else []
        clean_id = parts[2] if len(parts) > 2 else (parts[-1] if parts else msg_id)

        from_jid = wpp_msg.get("from", "")
        to_jid = wpp_msg.get("to", "")

        # Safely parse fromMe supporting boolean, string representation, or ID prefix fallback
        from_me_val = wpp_msg.get("fromMe")
        if from_me_val is not None:
            if isinstance(from_me_val, bool):
                from_me = from_me_val
            else:
                from_me = (str(from_me_val).lower() == "true")
        else:
            from_me = (parts[0] == "true") if parts else False

        # Detect status/story messages: WPPConnect sends them with to="status@broadcast"
        # or sets isStatus=True.  The real sender is in the "from" field.
        is_status = (to_jid or "") == "status@broadcast" or wpp_msg.get("isStatus", False)

        if is_status:
            remote_jid = "status@broadcast"
            status_participant = self._clean_jid(from_jid)
        else:
            key_remote = ""
            wpp_id_obj = wpp_msg.get("id")
            if isinstance(wpp_id_obj, dict):
                key_remote = wpp_id_obj.get("remote", "")
            if not key_remote and len(parts) > 1:
                key_remote = parts[1]

            if key_remote:
                remote_jid = self._clean_jid(key_remote)
            else:
                remote_jid = self._clean_jid(to_jid if from_me else from_jid)
            status_participant = ""

        # A quote stand-in has no t (core/wpp_message_time.py): "now" is only
        # the last resort, flagged so a sync keeps the time already stored.
        ts = wpp_message_seconds(wpp_msg)
        timestamp_guessed = not wpp_time_is_real(wpp_msg)
        if ts is None:
            ts = int(time.time())

        msg_type = wpp_msg.get("type", "chat")
        # Older Neonize builds stored these proto messages as "unknown" while
        # retaining their button payloads. Recognize them when history is read
        # again so existing conversations gain their text and options too.
        if msg_type == "unknown":
            if isinstance(wpp_msg.get("dynamicReplyButtons"), list):
                msg_type = "buttons"
            elif isinstance(wpp_msg.get("interactivePayload"), dict):
                msg_type = "interactive"
            elif isinstance(wpp_msg.get("hydratedButtons"), list):
                msg_type = "template"
            elif isinstance(wpp_msg.get("list"), dict):
                msg_type = "list"
        is_video_message = msg_type == "ptv"
        if is_video_message:
            # A video message (recorded with the camera button, sent in place
            # of a voice note) is type "ptv"; unmapped, it showed as
            # incompatible. It is a video that keeps its own label.
            msg_type = "video"
        conversation = wpp_msg.get("body", "") or wpp_msg.get("text", "")
        # Meta AI's replies are "rich_response" messages with no body: the
        # words are in richResponse/unifiedResponse (core/meta_ai.py). Without
        # this the reply rendered as a row holding only the sender and time.
        _is_rich_reply = msg_type == "rich_response"
        if msg_type == "rich_response":
            rich_text = rich_response_text(wpp_msg)
            if rich_text:
                conversation = rich_text
                msg_type = "chat"

        # WPPConnect's own message model flattens WhatsApp's OG link-preview
        # metadata (title/description/canonicalUrl — same proto fields
        # sender.layer.js's own sendLinkPreview() writes on the way out)
        # straight onto the raw message object rather than nesting it, and
        # most link-preview text still arrives with type "chat" like any
        # other plain text message — not "extendedText". Promoting those to
        # extendedTextMessage (like a real quote/mention already does further
        # down) is what makes _get_message_content() render the preview at
        # all; a "chat" message never carries anything but conversation text.
        _link_preview_title = wpp_msg.get("title") or ""
        _link_preview_description = wpp_msg.get("description") or ""
        _link_preview_url = wpp_msg.get("canonicalUrl") or wpp_msg.get("matchedText") or ""
        _has_link_preview = bool(_link_preview_title or _link_preview_description)

        def _with_link_preview(ext):
            if _has_link_preview:
                ext["title"] = _link_preview_title
                ext["description"] = _link_preview_description
                if _link_preview_url:
                    ext["canonicalUrl"] = _link_preview_url
            return ext

        def _safe_media_key(val):
            if not val:
                return ""
            if isinstance(val, (bytes, bytearray)):
                import base64
                return base64.b64encode(val).decode("utf-8")
            if isinstance(val, dict) and "data" in val:
                return val
            if isinstance(val, str):
                return val
            return ""

        message_content = {}
        _promoted_to_extended_text = False
        _is_edit_event = False
        if is_view_once_unavailable(wpp_msg):
            # A view-once message, which WhatsApp never delivers to a linked
            # device: a `ciphertext` that is not waiting for anything. Its own
            # type, so the live funnel does not drop it as a placeholder and
            # it counts, notifies and reads out (core/view_once.py, #47).
            msg_type = VIEW_ONCE_UNAVAILABLE_TYPE
            message_content = {VIEW_ONCE_UNAVAILABLE_TYPE: {}}
        elif msg_type == "chat":
            if _has_link_preview:
                message_content = {
                    "extendedTextMessage": _with_link_preview({"text": conversation})
                }
                _promoted_to_extended_text = True
            else:
                message_content = {"conversation": conversation}
        elif msg_type == "extendedText":
            message_content = {
                "extendedTextMessage": _with_link_preview({"text": conversation})
            }
        elif msg_type in ("audio", "ptt"):
            media_data = wpp_msg.get("mediaData") if isinstance(wpp_msg.get("mediaData"), dict) else {}
            seconds_val = _media_seconds(wpp_msg)

            # Keep the original audio metadata.  Save As resolves the filename
            # extension from these values; dropping them here made every
            # received non-PTT audio with no local filename fall through to
            # the old hard-coded .mp3 fallback even when WPPConnect reported
            # audio/ogg, audio/mp4 (M4A), audio/aac, audio/wav, etc.
            audio_mimetype = wpp_msg.get("mimetype") or media_data.get("mimetype") or ""
            audio_file_name = (
                wpp_msg.get("filename") or wpp_msg.get("fileName") or wpp_msg.get("title")
                or media_data.get("filename") or media_data.get("fileName") or media_data.get("title")
                or ""
            )
            audio_message = {
                "url": wpp_msg.get("clientUrl", ""),
                "seconds": seconds_val,
                "mediaKey": _safe_media_key(wpp_msg.get("mediaKey")),
            }
            if audio_mimetype:
                audio_message["mimetype"] = audio_mimetype
            if audio_file_name:
                audio_message["fileName"] = audio_file_name
            audio_size = wpp_media_size(wpp_msg)
            if audio_size:
                audio_message[MEDIA_SIZE_KEY] = audio_size

            message_content = {"audioMessage": audio_message}
            # Preserve the PTT/voice-note flag: WPPConnect reports voice notes
            # with type="ptt", but that raw type is later mapped to
            # "audioMessage" (see type_mapping below) and the flag would be
            # silently dropped. ConversationsPanel._is_voice_message() decides
            # whether an audio chains into the sequential PTT playback (and
            # how it is labelled/saved) from this very flag — without it,
            # received voice notes never chained, while own recordings (whose
            # virtual message always carries ptt=True) did.
            is_ptt = (
                msg_type == "ptt"
                or bool(wpp_msg.get("isPtt"))
                or bool((wpp_msg.get("mediaData") or {}).get("ptt"))
            )
            if is_ptt:
                message_content["audioMessage"]["ptt"] = True
        elif msg_type == "image":
            # NOTE: do NOT fall back to wpp_msg["body"] for the caption — for
            # media messages WPPConnect puts the base64 JPEG thumbnail in `body`,
            # which then showed up as raw base64 instead of the caption.
            img_caption = wpp_msg.get("caption", "") or ""
            if looks_like_binary_blob(img_caption):
                img_caption = ""
            message_content = {
                "imageMessage": {
                    "caption": img_caption,
                    "url": wpp_msg.get("clientUrl", ""),
                    "mimetype": wpp_msg.get("mimetype", "image/jpeg"),
                    "mediaKey": _safe_media_key(wpp_msg.get("mediaKey"))
                }
            }
            image_size = wpp_media_size(wpp_msg)
            if image_size:
                message_content["imageMessage"][MEDIA_SIZE_KEY] = image_size
        elif msg_type == "video":
            seconds_val = _media_seconds(wpp_msg)
            vid_caption = wpp_msg.get("caption", "") or ""
            if looks_like_binary_blob(vid_caption):
                vid_caption = ""
            message_content = {
                "videoMessage": {
                    "caption": vid_caption,
                    "seconds": seconds_val,
                    "gifPlayback": wpp_msg.get("isGif", False) or wpp_msg.get("gifPlayback", False),
                    "ptv": is_video_message,
                    "url": wpp_msg.get("clientUrl", ""),
                    "mimetype": wpp_msg.get("mimetype", "video/mp4"),
                    "mediaKey": _safe_media_key(wpp_msg.get("mediaKey"))
                }
            }
            video_size = wpp_media_size(wpp_msg)
            if video_size:
                message_content["videoMessage"][MEDIA_SIZE_KEY] = video_size
        elif msg_type == "document":
            # A normal send/receive populates the top-level convenience
            # fields (filename/size) WPPConnect's wa-js model sets on the
            # raw message object. A FORWARDED document doesn't get those
            # top-level fields populated the same way — only the nested
            # mediaData carries the real name/size — so without this
            # fallback (mirroring the audio/video branches above, which
            # already fall back into mediaData for duration) every forwarded
            # document rendered as the generic "Document" placeholder with a
            # 0-byte size.
            media_data = wpp_msg.get("mediaData") if isinstance(wpp_msg.get("mediaData"), dict) else {}
            doc_file_name = (
                wpp_msg.get("filename") or wpp_msg.get("fileName") or wpp_msg.get("title")
                or media_data.get("filename") or media_data.get("fileName") or media_data.get("title")
                or "Document"
            )
            doc_file_length = (
                wpp_msg.get("size") or wpp_msg.get("fileLength")
                or media_data.get("size") or media_data.get("fileLength")
                or 0
            )
            # Like image/video, WPPConnect exposes the real caption in the
            # top-level caption field. `body` may be binary thumbnail data and
            # must not be used as a fallback.
            doc_caption = wpp_msg.get("caption", "") or ""
            if looks_like_binary_blob(doc_caption):
                doc_caption = ""
            message_content = {
                "documentMessage": {
                    "caption": doc_caption,
                    "fileName": doc_file_name,
                    "fileLength": doc_file_length,
                    "url": wpp_msg.get("clientUrl", ""),
                    "mimetype": wpp_msg.get("mimetype") or media_data.get("mimetype", ""),
                    "mediaKey": _safe_media_key(wpp_msg.get("mediaKey"))
                }
            }
        elif msg_type == "sticker":
            message_content = {
                "stickerMessage": {
                    "url": wpp_msg.get("clientUrl", ""),
                    "mimetype": wpp_msg.get("mimetype", "image/webp"),
                    "mediaKey": _safe_media_key(wpp_msg.get("mediaKey"))
                }
            }
            sticker_sound = sticker_audio_from_wpp(wpp_msg)
            if sticker_sound:
                message_content["stickerMessage"]["stickerAudio"] = sticker_sound
            # Animated, emojis, the author's label, a reaction (core/stickers.py)
            message_content["stickerMessage"].update(sticker_details_from_wpp(wpp_msg))
        elif msg_type == "sticker-pack":
            # A sticker pack shared in the chat. Unmapped, its body (the
            # pack's thumbnail) fell through to the text fallback below.
            message_content = {"stickerPackMessage": sticker_pack_from_wpp(wpp_msg)}
        elif msg_type in ("location", "liveLocation"):
            # main.py/conversations.py both already handle locationMessage /
            # liveLocationMessage (rendered as a static "📍 Localização" bubble
            # today, coordinates kept here for when that changes) — this type
            # had no branch here at all, so a shared live location silently
            # fell through with no message_content and no matching entry in
            # type_mapping below, meaning it rendered as nothing.
            loc_key = "liveLocationMessage" if msg_type == "liveLocation" else "locationMessage"
            message_content = {
                loc_key: {
                    "degreesLatitude": wpp_msg.get("lat"),
                    "degreesLongitude": wpp_msg.get("lng"),
                    "name": wpp_msg.get("loc") or wpp_msg.get("body") or "",
                }
            }
        elif msg_type in ("vcard", "multi_vcard"):
            # The card text must travel with the name: without it the contact
            # arrived empty, with no number to show, copy or chat with.
            message_content = {"contactMessage": contact_message_payload(wpp_msg)}
        elif msg_type in ("pollCreation", "poll_creation"):
            # WhatsApp Web's type is "poll_creation" (wa-js sends exactly that);
            # "pollCreation" is what this branch used to wait for, so a real
            # poll fell through to the unsupported-message fallback.
            message_content = {
                "pollCreationMessage": poll_message_from_wpp(wpp_msg)
            }
        elif msg_type == events.WPP_TYPE:
            # a WhatsApp event: name, date, place, call link (core/events.py)
            message_content = {events.EVENT_MESSAGE_TYPE: events.event_from_wpp(wpp_msg)}
        elif msg_type in channel_invites.WPP_TYPES:
            # an invitation to follow a channel or to be its admin
            invite = channel_invites.from_wpp(msg_type, wpp_msg)
            if invite is not None:
                msg_type, message_content = invite
        elif msg_type == group_invites.WPP_TYPE:
            # an invitation to join a group (issue 1160)
            invite = group_invites.from_wpp(msg_type, wpp_msg)
            if invite is not None:
                msg_type, message_content = invite
        elif msg_type == "buttons":
            message_content = {
                "buttonsMessage": {
                    "contentText": conversation,
                    "buttons": wpp_msg.get("dynamicReplyButtons") or [],
                }
            }
        elif msg_type == "list":
            message_content = {
                "listMessage": wpp_msg.get("list") or {"description": conversation}
            }
        elif msg_type == "template":
            message_content = {
                "templateMessage": {"hydratedContentText": conversation,
                                    "hydratedButtons": wpp_msg.get("hydratedButtons") or []}
            }
        elif msg_type == "interactive":
            order_update = order_update_payload(wpp_msg)
            if order_update is not None:
                message_content = {ORDER_UPDATE_MESSAGE_TYPE: order_update}
                msg_type = "order_update"
            else:
                message_content = {"interactiveMessage": {"body": {"text": conversation},
                    "interactivePayload": wpp_msg.get("interactivePayload") or {}}}
        elif msg_type == "buttons_response":
            message_content = {"buttonsResponseMessage": {
                "selectedDisplayText": conversation,
                "selectedButtonID": wpp_msg.get("selectedButtonID") or ""}}
        elif msg_type == "list_response":
            message_content = {"listResponseMessage": {
                "title": conversation,
                "singleSelectReply": {"selectedRowId": wpp_msg.get("selectedRowID") or ""}}}
        elif msg_type == "revoked":
            # WPPConnect gives the revoke event its own serialized `id` and
            # points at the message being deleted through protocolMessageKey.
            # If we keep the event id here, on_new_message() sees no duplicate
            # key and appends a second row ("Mensagem apagada") beside the
            # original content. Normalize the tombstone onto the target id so
            # the existing record is mutated in place by _apply_remote_revoke().
            revoke_target_id = clean_message_id(wpp_msg.get("protocolMessageKey"))
            if revoke_target_id:
                clean_id = revoke_target_id
            message_content = {
                "protocolMessage": {
                    "type": 3,
                    "key": revoke_target_id,
                }
            }
        elif msg_type == "protocol" and wpp_msg.get("subtype") == "message_edit":
            # An edit's protocol message, never a message itself — see
            # core/message_edit.py. Its `body` is the edited text, and without
            # this branch the text fallback below rendered it as a brand-new
            # message under an id nothing had stored (reproduced live).
            #
            # Deliberately limited to `message_edit`, the only subtype that has
            # been observed. Any other `protocol` subtype keeps going through
            # the generic handling below exactly as before: hiding one nobody
            # has seen would be a guess, and a guess that could hide content.
            message_content = {
                "protocolMessage": {
                    "type": MESSAGE_EDIT,
                    "key": clean_message_id(wpp_msg.get("protocolMessageKey")),
                }
            }
            _is_edit_event = True
        elif msg_type == "call_log":
            # A voice/video call, which WhatsApp keeps as a message of its own
            # in the chat (core/call_log.py). With no branch here it reached
            # the list as an unhandled type with every call field dropped.
            message_content = {CALL_LOG_MESSAGE_TYPE: call_log_payload(wpp_msg)}
        elif msg_type == "order":
            # A cart sent to a business (core/commerce.py). With no branch
            # here it was an unmapped type and never reached the list.
            message_content = {ORDER_MESSAGE_TYPE: order_payload(wpp_msg)}
        elif msg_type == "product":
            # An item of a business's catalog. Its `body` is the picture's
            # thumbnail: left to the text fallback below it became a row of
            # base64, or "unsupported message".
            message_content = {PRODUCT_MESSAGE_TYPE: product_payload(wpp_msg)}
        elif msg_type == "gp2":
            # Group membership/settings notifications (join, leave, removed,
            # promoted, subject/description/picture change, …). WPPConnect
            # carries the specific action in "subtype" and the affected
            # participants in "recipients".
            sender_obj = wpp_msg.get("sender")
            author_raw = wpp_msg.get("author") or (
                sender_obj.get("id", "") if isinstance(sender_obj, dict) else ""
            )
            # "recipients" entries can be raw JID strings or WPPConnect Wid
            # objects ({"server":..., "user":..., "_serialized":...}) — always
            # normalize to plain strings here so downstream UI code (which
            # expects to call string methods like .endswith() on each one)
            # never has to guard against a dict slipping through.
            raw_recipients = wpp_msg.get("recipients") or []
            clean_recipients = [
                self._clean_jid(r) for r in raw_recipients if self._clean_jid(r)
            ]
            # "body" carries the payload of the change — the new group name for
            # a subject change, the new description for a description change,
            # or the on/off value for a settings change. Dropping it (as this
            # did) is why those events could only be rendered as a vague
            # "group update" with no indication of what was actually changed.
            message_content = {
                "groupNotification": {
                    "subtype": wpp_msg.get("subtype", ""),
                    "recipients": clean_recipients,
                    "author": self._clean_jid(author_raw) if author_raw else "",
                    "body": wpp_msg.get("body") or wpp_msg.get("subject") or "",
                    "value": wpp_msg.get("value"),
                }
            }

        # Fallback to plain text if the message type is unsupported/unmapped but contains body text.
        # Excludes a bare JID: WPPConnect's raw payload for internal
        # notification-only events (observed for a contact's security-code/
        # E2E-identity-change notice, "type" unmapped above and no real
        # message content at all) stuffs the JID of whoever triggered it
        # into this same "body" field — treating that as chat text leaked
        # the contact's raw @lid into the conversation as if they had sent
        # it as a message. Leaving message_content empty here instead falls
        # through to the unmapped-type handling below, which is already
        # correctly excluded from display/unread/notifications elsewhere
        # (see is_countable_message()'s docstring in main.py).
        if not message_content and conversation and not looks_like_jid(conversation):
            msg_type = "chat"
            message_content = {"conversation": conversation}

        type_mapping = {
            "chat": "conversation",
            "audio": "audioMessage",
            "ptt": "audioMessage",
            "image": "imageMessage",
            "video": "videoMessage",
            "document": "documentMessage",
            "sticker": "stickerMessage",
            "sticker-pack": "stickerPackMessage",
            "vcard": "contactMessage",
            "multi_vcard": "contactMessage",
            "pollCreation": "pollCreationMessage",
            "poll_creation": "pollCreationMessage",
            events.WPP_TYPE: events.EVENT_MESSAGE_TYPE,
            "buttons": "buttonsMessage",
            "list": "listMessage",
            "template": "templateMessage",
            "interactive": "interactiveMessage",
            "buttons_response": "buttonsResponseMessage",
            "list_response": "listResponseMessage",
            "revoked": "protocolMessage",
            "extendedText": "extendedTextMessage",
            "gp2": "groupNotification",
            "location": "locationMessage",
            "liveLocation": "liveLocationMessage",
            "call_log": CALL_LOG_MESSAGE_TYPE,
            "order": ORDER_MESSAGE_TYPE,
            "order_update": ORDER_UPDATE_MESSAGE_TYPE,
            "product": PRODUCT_MESSAGE_TYPE,
        }
        mapped_type = type_mapping.get(msg_type, msg_type)
        if _promoted_to_extended_text:
            mapped_type = "extendedTextMessage"
        if _is_edit_event:
            mapped_type = "protocolMessage"

        ack = wpp_msg.get("ack")
        message_updates = []
        if ack is not None:
            # Same translation as on_wpp_ack — a negative ack here means the
            # send failed and must not be passed through raw (it rendered as no
            # status at all, indistinguishable from a message still in flight).
            mapped_status = ack_to_status(ack)
            if mapped_status is not None:
                message_updates.append({"status": str(mapped_status)})

        normalized = {
            "key": {
                "remoteJid": remote_jid,
                "fromMe": from_me,
                "id": clean_id
            },
            "pushName": (wpp_msg.get("sender") or {}).get("pushname") or wpp_msg.get("notifyName") or "",
            "message": message_content,
            "messageTimestamp": ts,
            "messageType": mapped_type,
            "MessageUpdate": message_updates
        }

        # The dispatcher distinguishes a history replay from a fresh message
        # using this upstream flag. Dropping it here sent raw WPP history
        # through on_new_message(), appending yesterday's rows as new arrivals.
        if "isMdHistoryMsg" in wpp_msg:
            normalized["isMdHistoryMsg"] = wpp_msg["isMdHistoryMsg"]
        if timestamp_guessed:
            normalized[GUESSED_TIMESTAMP] = True

        # WhatsApp Web's own record that the message was edited — without it the
        # "Editada" marker only ever existed locally and every sync erased it
        # (core/message_edit.server_marks_edited()).
        if not _is_edit_event and server_marks_edited(wpp_msg):
            normalized["_edited"] = True
        if _is_rich_reply:
            normalized[RICH_REPLY_FLAG] = True
        old_sticker_packs.confirm_text(normalized, wpp_msg.get("type"))
        normalized.update(remote_star_state(wpp_msg))
        buttons = business_buttons(wpp_msg)
        if wpp_msg.get("businessTemplateIncomplete") is True:
            normalized["businessTemplateIncomplete"] = True
        if wpp_msg.get("businessHeaderKind"):
            normalized["businessHeaderKind"] = wpp_msg["businessHeaderKind"]
        if buttons:
            normalized["businessButtons"] = buttons
        replies = comment_count(wpp_msg.get("replyCount"))
        if replies is not None:
            normalized["replyCount"] = replies
        # A channel update's server id: what pinning it names (core/channels.py).
        if remote_jid.endswith("@newsletter") and server_id_of(wpp_msg):
            normalized["serverId"] = server_id_of(wpp_msg)

        # Status messages: include the real sender as participant
        if status_participant:
            normalized["key"]["participant"] = status_participant

        participant = (
            wpp_msg.get("author")
            or wpp_msg.get("participant")
            or (wpp_msg.get("key") or {}).get("participant")
            or (wpp_msg.get("sender") or {}).get("id")
            or ""
        )
        if participant:
            normalized["key"]["participant"] = self._clean_jid(participant)

        # A group call record names no author; its row reads "<caller>: Ligação
        # de voz perdida" only if the caller becomes the participant. Never on
        # our own record: on_new_message() learns my_lid from a fromMe
        # message's participant, and a call we joined was created by someone
        # else -- their @lid would become ours. Our row reads "Eu:" anyway.
        if (msg_type == "call_log" and not participant and not from_me
                and remote_jid.endswith("@g.us")):
            creator = call_log_creator(wpp_msg)
            if creator:
                normalized["key"]["participant"] = creator

        quoted_msg = wpp_msg.get("quotedMsg")
        quoted_msg_obj = wpp_msg.get("quotedMsgObj")
        quoted_stanza_id = wpp_msg.get("quotedStanzaID") or wpp_msg.get("quotedStanzaId")
        quoted_participant = wpp_msg.get("quotedParticipant")

        # Fallback to WPPConnect/Baileys contextInfo if WPPConnect quote fields are missing
        ctx_info = wpp_msg.get("contextInfo")
        if not ctx_info and isinstance(wpp_msg.get("message"), dict):
            sub_msg = wpp_msg.get("message")
            for sub_key in ("extendedTextMessage", "imageMessage", "videoMessage", "audioMessage", "documentMessage"):
                if isinstance(sub_msg.get(sub_key), dict):
                    ctx_info = sub_msg[sub_key].get("contextInfo")
                    if ctx_info:
                        break
        # isForwarded is a real WhatsApp protocol field (contextInfo.isForwarded
        # in the raw proto; WPPConnect's own Message model also exposes it as a
        # convenience top-level boolean — see node_modules/@wppconnect-team/
        # wppconnect's message.d.ts) present for ANY message that was forwarded,
        # from anyone, not just ones this app itself forwarded. It used to be
        # silently dropped here since this function only ever built a
        # contextInfo dict when there was a quote or a mention.
        is_forwarded = bool(wpp_msg.get("isForwarded"))
        if isinstance(ctx_info, dict):
            if not quoted_stanza_id:
                quoted_stanza_id = ctx_info.get("stanzaId")
            if not quoted_participant:
                quoted_participant = ctx_info.get("participant")
            if not quoted_msg:
                quoted_msg = ctx_info.get("quotedMessage")
            if not is_forwarded:
                is_forwarded = bool(ctx_info.get("isForwarded"))


        # Determine if there is any quoted context
        has_quote = False
        clean_quoted_id = ""
        participant_jid = ""
        quoted_body = ""

        # 1. Start with the top-level keys which are the most reliable in WPPConnect
        if quoted_stanza_id:
            has_quote = True
            clean_quoted_id = quoted_stanza_id
            if isinstance(clean_quoted_id, str) and "_" in clean_quoted_id:
                parts = clean_quoted_id.split("_")
                clean_quoted_id = parts[2] if len(parts) > 2 else parts[-1]

        if quoted_participant:
            has_quote = True
            participant_jid = self._clean_jid(quoted_participant)

        # 2. Extract content from quotedMsg (dictionary or string)
        if isinstance(quoted_msg, dict):
            has_quote = True
            if not quoted_body:
                quoted_body = (
                    quoted_msg.get("body")
                    or quoted_msg.get("caption")
                    or quoted_msg.get("conversation")
                    or (quoted_msg.get("extendedTextMessage") or {}).get("text")
                    or ""
                )
            
            # Fallbacks if top-level fields were missing
            if not clean_quoted_id:
                quoted_id = quoted_msg.get("id")
                if isinstance(quoted_id, dict):
                    quoted_id = quoted_id.get("_serialized", "")
                if quoted_id:
                    parts = quoted_id.split("_")
                    clean_quoted_id = parts[2] if len(parts) > 2 else parts[-1]
            
            if not participant_jid:
                author = quoted_msg.get("author") or (quoted_msg.get("sender") or {}).get("id") or ""
                if author:
                    # author (and .sender.id) can be a raw WPPConnect Wid
                    # object ({"server":..., "user":..., "_serialized":...})
                    # rather than a plain string — the sibling quotedMsgObj
                    # branch below already accounts for this via _clean_jid();
                    # calling .replace() directly here raised AttributeError,
                    # which _normalize_wpp_message's only caller swallows with
                    # a bare `except Exception: print(...)` — silently
                    # dropping the entire live message, not just its quote.
                    participant_jid = self._clean_jid(author)

        elif isinstance(quoted_msg, str) and quoted_msg:
            has_quote = True
            if not clean_quoted_id:
                clean_quoted_id = quoted_msg
                if "_" in clean_quoted_id:
                    parts = clean_quoted_id.split("_")
                    clean_quoted_id = parts[2] if len(parts) > 2 else parts[-1]

        # 3. Extract content from quotedMsgObj (alternative dictionary)
        if isinstance(quoted_msg_obj, dict):
            has_quote = True
            if not quoted_body:
                quoted_body = (
                    quoted_msg_obj.get("body")
                    or quoted_msg_obj.get("caption")
                    or quoted_msg_obj.get("conversation")
                    or (quoted_msg_obj.get("extendedTextMessage") or {}).get("text")
                    or ""
                )
            
            if not clean_quoted_id:
                quoted_id = quoted_msg_obj.get("id")
                if isinstance(quoted_id, dict):
                    quoted_id = quoted_id.get("_serialized", "")
                if quoted_id:
                    parts = quoted_id.split("_")
                    clean_quoted_id = parts[2] if len(parts) > 2 else parts[-1]
            
            if not participant_jid:
                author = quoted_msg_obj.get("author") or (quoted_msg_obj.get("sender") or {}).get("id") or ""
                if author:
                    participant_jid = self._clean_jid(author)

        wpp_mentioned = wpp_msg.get("mentionedJidList") or []
        mentioned_jids = [
            self._clean_jid(m)
            for m in wpp_mentioned
            if m
        ]

        if has_quote or mentioned_jids or is_forwarded:
            # Store only a slim quoted preview — never the full quoted message,
            # whose thumbnail/mediaKey/directPath/hashes bloat messages.dat and
            # slow conversation loading without ever being read by the UI.
            if isinstance(quoted_msg, dict):
                quoted_msg_payload = _slim_quoted_message(quoted_msg)
            else:
                quoted_msg_payload = {"conversation": (quoted_body or "")[:300]}
            context_info = {}
            if has_quote:
                context_info["stanzaId"] = clean_quoted_id
                context_info["participant"] = participant_jid
                context_info["quotedMessage"] = quoted_msg_payload
                quoted_remote = wpp_msg.get("quotedRemoteJid") or (
                    ctx_info.get("remoteJid") if isinstance(ctx_info, dict) else None
                )
                if not quoted_remote and any(
                    "status@broadcast" in str(value or "")
                    for value in (quoted_stanza_id, wpp_msg.get("quotedMsgId"))
                ):
                    quoted_remote = "status@broadcast"
                if quoted_remote:
                    context_info["remoteJid"] = self._clean_jid(quoted_remote)
            if mentioned_jids:
                context_info["mentionedJid"] = mentioned_jids
            if is_forwarded:
                context_info["isForwarded"] = True

            # If msg_type is conversation, promote it to extendedTextMessage
            if mapped_type == "conversation":
                mapped_type = "extendedTextMessage"
                normalized["messageType"] = "extendedTextMessage"
                normalized["message"] = {
                    "extendedTextMessage": {
                        "text": conversation,
                        "contextInfo": context_info
                    }
                }
            else:
                # Put under specific sub-keys (e.g. imageMessage, videoMessage) if they exist
                for sub_key in CONTEXT_SUB_KEYS:
                    if sub_key in normalized["message"] and isinstance(normalized["message"][sub_key], dict):
                        normalized["message"][sub_key]["contextInfo"] = context_info

        # Last: a reply that quotes had its message rebuilt just above.
        if _is_rich_reply and normalized["message"]:
            spoken = reply_audio_from_wpp(wpp_msg)
            if spoken:
                normalized["message"][REPLY_AUDIO] = spoken

        return normalized
