"""GroupsMixin — part of MainWindow (see main_window/__init__.py).

Moved verbatim out of main.py. Methods run with ``self`` bound to the
MainWindow instance, so every attribute set in MainWindow.__init__ is
available here.
"""

import logging
import threading
import time
import wx
from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from core.utils import (
    parse_bool_flag as _parse_bool_flag,
    group_setting_notif_value,
)
from core.api_client import (
    api_get,
    api_post,
)
from core.number_lookup import resolve_typed_number
from core.group_membership import membership_from_notification
from core.group_operations import (
    created_group, member_aliases, member_failure_codes, member_outcomes, refusal_key)
from main_window.identity import write_off_ui_thread
from main_window.identity_rules import (
    group_participant_admin_flag,
    group_send_permission_from_metadata,
    participant_digits,
    set_group_participant_admin,
    unexpired_group_send_verdict,
)


# One lock per group, so a slow answer for one group never holds up the threads
# of another; the guard only protects the two dicts.
_GROUP_INFO_GUARD = threading.Lock()

#: Reads and writes the saved send permissions as one step
#: (_persist_group_send_perms()).
_GROUP_SEND_PERMS_WRITE_GUARD = threading.Lock()
_GROUP_INFO_LOCKS: dict = {}
_GROUP_INFO_LOCKS_MAX = 64



def group_info_refused(body) -> bool:
    """Whether a failed group-info said the group cannot be read at all: the
    account is not in it, or it does not exist (the Neonize bridge names
    these). Reported: the names of ~40 groups the account had left were asked
    again on every resync, 9,570 failures in a day, each holding a thread the
    sends also wait for. A timeout or a dropped connection is not a refusal:
    it is asked again. The refusal lasts the run, so a group joined again is
    named after the next start."""
    return isinstance(body, dict) and body.get("code") in ("not_in_group", "group_not_found")

class GroupsMixin:
    """Group metadata: names, send permissions, admin/settings/subject changes and
    group management actions.
    """

    _GROUP_SEND_PERMS_MAX_AGE_SECONDS = 24 * 3600

    def _is_group_send_restricted(self, chat: dict) -> bool:
        """True when `chat` is a WhatsApp group set to "only admins can send
        messages" (Baileys/WPPConnect's groupMetadata.announce) and the
        current user isn't one of those admins.

        Only ever reads group metadata local sync already has — this must
        stay synchronous and side-effect-free since it runs from
        """
        jid = chat.get("remoteJid", "")
        if not jid.endswith("@g.us"):
            return False
        stored = unexpired_group_send_verdict(
            getattr(self, "_group_send_perms", {}).get(jid),
            time.time(), self._GROUP_SEND_PERMS_MAX_AGE_SECONDS)
        if stored is None:
            stored = {}
        verdict = group_send_permission_from_metadata(
            chat,
            participant_digits(getattr(self, "my_jid", "")),
            participant_digits(getattr(self, "my_lid", "")),
            self._phone_digits_equivalent,
            known_am_admin=stored.get("am_admin"),
        )
        if verdict is None:
            verdict = stored
        return bool(verdict.get("announce")) and not bool(verdict.get("am_admin"))

    def _am_group_admin(self, chat: dict) -> bool:
        """True when the user is an admin of group `chat`.

        Reads the participants the chat carries; on Neonize list-chats gives
        none, so the verdict recorded when the group was opened (group-info)
        stands in. Without it "delete for everyone" of another member's message
        was never offered to a group's admin."""
        if not isinstance(chat, dict):
            return False
        group_meta = chat.get("groupMetadata")
        if not isinstance(group_meta, dict):
            group_meta = {}
        flag = group_participant_admin_flag(
            group_meta.get("participants") or chat.get("participants") or [],
            participant_digits(getattr(self, "my_jid", "")),
            participant_digits(getattr(self, "my_lid", "")),
            self._phone_digits_equivalent,
        )
        if flag is not None:
            return flag
        stored = unexpired_group_send_verdict(
            getattr(self, "_group_send_perms", {}).get(chat.get("remoteJid", "")),
            time.time(), self._GROUP_SEND_PERMS_MAX_AGE_SECONDS)
        return bool((stored or {}).get("am_admin"))

    def _record_group_send_perms(self, jid: str, chat: dict) -> "dict | None":
        if not hasattr(self, "_group_send_perms"):
            self._group_send_perms = {}
        previous = unexpired_group_send_verdict(
            self._group_send_perms.get(jid),
            time.time(), self._GROUP_SEND_PERMS_MAX_AGE_SECONDS)
        verdict = group_send_permission_from_metadata(
            chat,
            participant_digits(getattr(self, "my_jid", "")),
            participant_digits(getattr(self, "my_lid", "")),
            self._phone_digits_equivalent,
            known_am_admin=(previous or {}).get("am_admin"),
        )
        if verdict is None:
            return None
        if (previous
                and previous.get("announce") == verdict["announce"]
                and previous.get("am_admin") == verdict["am_admin"]):
            return previous
        verdict["t"] = int(time.time())
        self._group_send_perms[jid] = verdict
        return verdict

    def _persist_group_send_perms(self):
        db = getattr(self, "db", None)
        if db is None:
            return

        # Off the UI thread: a live group event waited here behind a sync's
        # contact write and froze the window for 3.2 s. What is written is read
        # from memory when the write runs; reading and writing under one lock
        # keeps a sync worker's older copy from landing after a newer one.
        def _persist():
            try:
                with _GROUP_SEND_PERMS_WRITE_GUARD:
                    db.set_metadata_json(
                        "group_send_perms", dict(getattr(self, "_group_send_perms", {})))
            except Exception as exc:
                logging.warning(
                    "[group_send_perms] failed to persist send permissions: %s", exc)

        write_off_ui_thread(self, _persist)

    def _fill_group_name(self, jid: str) -> str:
        """Fetch group info from API and cache the name.

        Called lazily when a group has no cached name. Returns the group
        name or empty string on failure.
        """
        try:
            url = f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/group-info/{jid}"
            headers = {"Authorization": f"Bearer {self.token}"}
            resp = api_get(url, headers=headers, timeout=10)
            if not resp.ok:
                try:
                    body = resp.json()
                except ValueError:
                    body = None
                if group_info_refused(body):
                    self.__dict__.setdefault("_group_info_refused", set()).add(jid)
                    self._set_group_left(jid, True)
            if resp.ok:
                body = resp.json()
                info = body.get("response", body) if isinstance(body, dict) else {}
                name = info.get("name") or info.get("subject", "")
                if name:
                    if not hasattr(self, "_group_name_cache"):
                        self._group_name_cache = {}
                    self._group_name_cache[jid] = name
                    return name
        except Exception:
            pass
        return ""

    def _resolve_group_name_async(self, jid: str):
        """Look up a newly-seen group's name in the background.

        _fill_group_name() does a blocking HTTP request, so this must not run
        on the wx main thread (on_new_message is called via wx.CallAfter).
        """
        def _worker():
            name = self._fill_group_name(jid)
            if not name:
                return
            chat = self.chats.get(jid)
            if chat is None or self._group_name_from_chat_dict(chat):
                return
            chat["name"] = name
            self._schedule_save(dirty_jid=jid)
            wx.CallAfter(self._schedule_set_chats)
        threading.Thread(target=_worker, daemon=True, name="groups-resolve_group_name_async").start()

    def _apply_group_subject_change(self, remote_jid: str, chat: dict, msg: dict,
                                    live: bool = False) -> None:
        """Rename an already-known group chat when its WhatsApp subject changes.

        The "gp2"/subject-change system message (subtype "subject", new name
        in "body" — see WebSocketClient's gp2 handling) already got rendered
        as an in-chat notification, but nothing updated chat["name"] itself:
        the group kept showing its old name everywhere else (chat list,
        window title, tray tooltip, dialogs) until the next full sync
        happened to re-fetch group-info, which could be minutes/hours away
        or never for a group with no other activity. Applying it immediately
        here — from the same event that already told us the new name — keeps
        the chat list in sync instead of looking like the renamed group
        vanished.

        WPPConnect does not always fill that body in, though (observed live:
        the notification arrives and renders, but carries no new name, so this
        used to return empty-handed and the rename reached nothing). `live`
        turns on a background /group-info lookup for exactly that case — see
        _resolve_subject_change_async(). Only the live funnel passes it: doing
        it from history backfill would fire one HTTP request per past rename
        for names that are already long superseded.
        """
        if not remote_jid.endswith("@g.us"):
            return
        if msg.get("messageType") != "groupNotification":
            return
        notif = (msg.get("message") or {}).get("groupNotification") or {}
        if notif.get("subtype") != "subject":
            return
        new_name = (notif.get("body") or "").strip()
        if not new_name:
            logging.info(
                "[_apply_group_subject_change] Subject change for %s carried no new name "
                "(notification keys: %s) — resolving it from group-info: %s",
                remote_jid, sorted(notif.keys()), live,
            )
            if live:
                self._resolve_subject_change_async(remote_jid, chat, notif)
            return
        if chat.get("name") == new_name:
            return
        self._store_group_subject(remote_jid, chat, new_name)

    # Notification subtypes that change who is actually in the group — as
    # opposed to e.g. "promote"/"demote" (admin status only) or "subject"
    # (name only), neither of which add or remove anyone from the mention list.
    _GROUP_MEMBERSHIP_NOTIF_SUBTYPES = frozenset({"add", "remove", "invite", "leave"})

    def _refresh_mention_cache_on_membership_change(self, remote_jid: str, msg: dict) -> None:
        """Re-fetch @mention participants when a live add/remove notification
        arrives for the group currently open.

        _fetch_group_participants() (conversations.py) only ever runs when a
        group conversation is *opened* — nothing re-ran it while one stayed
        open, so a member who joined mid-conversation was invisible to @
        suggestions until the user closed and reopened the chat (or WinZapp
        happened to re-sync). The groupNotification that announces the join
        arrives over the same live socket messages already flow through, so
        reacting to it here catches the cache up within one HTTP round trip
        instead of leaving it stale for the rest of the session.
        """
        if not remote_jid.endswith("@g.us"):
            return
        if msg.get("messageType") != "groupNotification":
            return
        notif = (msg.get("message") or {}).get("groupNotification") or {}
        if notif.get("subtype") not in self._GROUP_MEMBERSHIP_NOTIF_SUBTYPES:
            return
        cp = getattr(self, "conversations_panel", None)
        if cp is None or cp.conversation is None:
            return
        if self._normalize_jid(cp.conversation.get("remoteJid", "")) != self._normalize_jid(remote_jid):
            return
        # the list changed: a read of the last seconds is not it any more
        with _GROUP_INFO_GUARD:
            self.__dict__.get("_group_info_recent", {}).pop(remote_jid, None)
        threading.Thread(
            target=cp._fetch_group_participants,
            args=(remote_jid,),
            daemon=True, name="groups-fetch_group_participants",
        ).start()

    _GROUP_ANNOUNCE_NOTIF_SUBTYPES = frozenset({"announce", "announcement", "restrict_messages"})
    _GROUP_RESTRICT_NOTIF_SUBTYPES = frozenset({"restrict", "locked", "settings"})
    _GROUP_ADMIN_NOTIF_SUBTYPES = frozenset({"promote", "promotion", "demote", "demotion"})

    def _apply_group_settings_change(self, remote_jid: str, chat: dict, msg: dict) -> None:
        if not remote_jid.endswith("@g.us"):
            return
        if msg.get("messageType") != "groupNotification":
            return
        notif = (msg.get("message") or {}).get("groupNotification") or {}
        subtype = (notif.get("subtype") or "").lower()
        if membership_from_notification(subtype) is not None:
            self._apply_group_membership_change(remote_jid, msg)
            return
        if subtype in self._GROUP_ADMIN_NOTIF_SUBTYPES:
            self._apply_group_admin_change(remote_jid, chat, notif, subtype)
            return
        is_announce = subtype in self._GROUP_ANNOUNCE_NOTIF_SUBTYPES
        if not is_announce and subtype not in self._GROUP_RESTRICT_NOTIF_SUBTYPES:
            return
        value = group_setting_notif_value(notif)
        if value is None:
            logging.info(
                "[_apply_group_settings_change] %s notification stated no value "
                "(keys: %s) — local state left untouched", subtype, sorted(notif.keys()))
            return
        group_meta = chat.get("groupMetadata")
        if not isinstance(group_meta, dict):
            group_meta = {}
            chat["groupMetadata"] = group_meta
        group_meta["announce" if is_announce else "restrict"] = value
        if not is_announce:
            return
        if self._record_group_send_perms(remote_jid, chat) is not None:
            self._persist_group_send_perms()
        cp = getattr(self, "conversations_panel", None)
        if cp is not None:
            wx.CallAfter(cp.refresh_composer_permissions, remote_jid)

    def _group_admin_notif_targets_me(self, notif: dict) -> "bool | None":
        targets = []
        for raw in (notif.get("recipients") or []):
            if isinstance(raw, dict):
                raw = raw.get("_serialized") or raw.get("id") or ""
            if isinstance(raw, str) and raw:
                targets.append(raw)
        if not targets:
            return None
        if not getattr(self, "my_jid", ""):
            return None
        undecidable = False
        for target in targets:
            if self._is_self_jid(target):
                return True
            if (target.endswith("@lid")
                    and target not in getattr(self, "_lid_to_phone", {})
                    and not getattr(self, "my_lid", "")):
                undecidable = True
        return None if undecidable else False

    def _apply_group_admin_change(self, remote_jid: str, chat: dict, notif: dict,
                                  subtype: str) -> None:
        targets_me = self._group_admin_notif_targets_me(notif)
        if targets_me is False:
            return
        if not hasattr(self, "_group_send_perms"):
            self._group_send_perms = {}
        cp = getattr(self, "conversations_panel", None)
        if targets_me is None:
            logging.info(
                "[_apply_group_admin_change] %s notification named no target "
                "this account can be matched against — dropping the stored "
                "verdict so the composer fails open", subtype)
            if self._group_send_perms.pop(remote_jid, None) is not None:
                self._persist_group_send_perms()
                if cp is not None:
                    wx.CallAfter(cp.refresh_composer_permissions, remote_jid)
            return
        is_admin = subtype in ("promote", "promotion")
        group_meta = chat.get("groupMetadata")
        if not isinstance(group_meta, dict):
            group_meta = {}
        set_group_participant_admin(
            group_meta.get("participants") or chat.get("participants") or [],
            is_admin,
            participant_digits(getattr(self, "my_jid", "")),
            participant_digits(getattr(self, "my_lid", "")),
            self._phone_digits_equivalent,
        )
        announce = _parse_bool_flag(group_meta.get("announce"))
        if announce is None:
            announce = _parse_bool_flag(chat.get("announce"))
        if announce is None:
            stored = unexpired_group_send_verdict(
                self._group_send_perms.get(remote_jid),
                time.time(), self._GROUP_SEND_PERMS_MAX_AGE_SECONDS)
            announce = None if stored is None else bool(stored.get("announce"))
        if announce is None:
            changed = self._group_send_perms.pop(remote_jid, None) is not None
        else:
            self._group_send_perms[remote_jid] = {
                "announce": bool(announce),
                "am_admin": is_admin,
                "t": int(time.time()),
            }
            changed = True
        if changed:
            self._persist_group_send_perms()
        if cp is not None:
            wx.CallAfter(cp.refresh_composer_permissions, remote_jid)

    def _resolve_subject_change_async(self, jid: str, chat: dict, notif: dict) -> None:
        """Fetch the group's current subject after a rename notification that
        did not carry it, and fill it in everywhere.

        /group-info is a live lookup and does know the new name — that is why
        the group-data dialog shows it correctly while the chat list does not:
        the list is built from list-chats, which serialises WhatsApp Web's own
        chat store, and that store can still be holding the old subject.

        The resolved name is written back into the notification's own body so
        the timeline row upgrades itself from "X changed the group name" to
        "X changed the group name to Y" (group_notif_subject_changed_to) —
        the renderer already prefers that wording whenever a body is present.

        _fill_group_name() blocks on HTTP, and the callers of this run on the
        wx main thread, hence the thread — same reason and shape as
        _resolve_group_name_async().
        """
        def _worker():
            name = self._fill_group_name(jid)
            if not name:
                logging.info(
                    "[_resolve_subject_change_async] group-info returned no name for %s", jid)
                return
            # Same dict the message record holds, so the stored notification
            # gains the name too and survives a conversation reopen.
            notif["body"] = name
            renamed = chat.get("name") != name
            if renamed:
                self._store_group_subject(jid, chat, name)
            self._schedule_save(dirty_jid=jid)
            wx.CallAfter(self._schedule_set_chats)
            # Re-render the open conversation so the notification row picks up
            # the name it was missing when it was first drawn.
            panel = getattr(self, "conversations_panel", None)
            if panel is not None and (panel.conversation or {}).get("remoteJid") == jid:
                wx.CallAfter(panel.populate_messages, True)
        threading.Thread(target=_worker, daemon=True, name="groups-resolve_subject_change_async").start()

    def _store_group_subject(self, jid: str, chat: dict, new_name: str) -> None:
        """Apply a resolved group name to the chat, the name cache and the
        conversation currently on screen."""
        chat["name"] = new_name
        self._group_name_cache = getattr(self, "_group_name_cache", {})
        self._group_name_cache[jid] = new_name
        if hasattr(self, "conversations_panel"):
            wx.CallAfter(self.conversations_panel.update_conversation_name, jid, new_name)

    def _reconcile_group_info_name(self, jid: str, info: dict) -> None:
        """Feed an authoritative /group-info name back into the chat list."""
        if not isinstance(info, dict):
            return
        new_name = (info.get("subject") or info.get("name") or "").strip()
        chat = self.chats.get(jid)
        if not new_name or chat is None or chat.get("name") == new_name:
            return
        self._store_group_subject(jid, chat, new_name)
        self._schedule_save(dirty_jid=jid)
        wx.CallAfter(self._schedule_set_chats)

    def on_group_subject_updated(self, remote_jid: str, new_subject: str) -> None:
        """Handle a live group subject update emitted from a gp2 notification."""
        # See _live_events_ready() — this is the third live funnel, gated for
        # the same reasons as on_new_message()/on_historical_message().
        #
        # It went ungated for as long as nothing emitted 'groups.update' at
        # all, which this method used to document about itself.  The gap
        # stopped being theoretical once createSessionUtil.ts started emitting
        # the event for gp2/subject notifications, which is why the gate lands
        # together with that.
        #
        # A rename dropped here is recovered by the same gp2 notification
        # arriving again through history backfill (on_historical_message →
        # _apply_group_subject_change), not by the sync: nothing re-fetches
        # /group-info for a group that already has a name, and list-chats
        # serialises WhatsApp Web's own store, which can still be holding the
        # old subject (see _apply_group_subject_change's docstring).
        if not self._live_events_ready():
            return
        new_name = new_subject.strip()
        if not new_name:
            return
        if remote_jid not in self.chats:
            # A group we were just added to: Neonize announces its name
            # (JoinedGroupEv) before the first message creates the chat, which
            # then showed up unnamed until the second message. Keep the name
            # for the chat to pick up when it is created.
            if remote_jid.endswith("@g.us"):
                self._group_name_cache = getattr(self, "_group_name_cache", {})
                self._group_name_cache[remote_jid] = new_name
            return

        chat = self.chats[remote_jid]
        if chat.get("name") == new_name:
            return

        # Not new_name itself: a group subject is free text (often a family
        # or company name) with no pattern the logging formatter's phone/JID
        # masking can catch.
        logging.info(f"[on_group_subject_updated] Updating group {remote_jid} name ({len(new_name)} chars)")
        self._store_group_subject(remote_jid, chat, new_name)

        self._schedule_save(dirty_jid=remote_jid)
        self._schedule_set_chats()

    def _resolve_missing_group_names(self):
        """Retry group-info lookups for groups still unnamed after sync.

        Runs on the background sync thread. Uses a few parallel workers so a
        large number of unresolved groups doesn't add much wall-clock time to
        the sync.
        """
        refused = getattr(self, "_group_info_refused", set())
        unresolved = [
            jid for jid, chat in list(self.chats.items())
            if jid.endswith("@g.us") and not self._group_name_from_chat_dict(chat)
            and jid not in refused
        ]
        if not unresolved:
            return
        max_workers = min(6, len(unresolved))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {pool.submit(self._fill_group_name, jid): jid for jid in unresolved}
            for fut in as_completed(futs):
                jid = futs[fut]
                try:
                    name = fut.result()
                except Exception:
                    name = ""
                if name:
                    self.chats[jid]["name"] = name
                    self._schedule_save(dirty_jid=jid)


    def get_group_info(self, jid: str) -> dict:
        """Fetch group metadata via GET /api/{session}/group-info/{groupId}"""
        url = (
            f"{self.wpp_server}:{self.wpp_port}"
            f"/api/{self.token}/group-info/{jid}"
        )
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json"
        }
        try:
            r = api_get(url, headers=headers, timeout=10)
            logging.info(f"[get_group_info] status={r.status_code} for {jid}")
            if r.status_code in (200, 201):
                res_data = r.json() or {}
                response = res_data.get("response") or {}
                logging.info(f"[get_group_info] response type={type(response).__name__} keys={list(response.keys()) if isinstance(response, dict) else response}")
                if isinstance(response, dict):
                    self._reconcile_group_info_name(jid, response)
                    self._remember_group_kind(jid, response)
                    self._remember_group_send_perms(jid, response)
                    self._note_group_info_participants(jid, response)
                    return response
                return {}
            try:
                body = r.json()
            except ValueError:
                body = None
            self._note_group_info_refused(jid, body)
        except Exception as e:
            logging.error(f"[get_group_info] error: {e}")
        return {}

    def _remember_group_kind(self, jid: str, info: dict) -> None:
        """Keep on the chat whether the group is a community's announcement
        group (groupMetadata.defaultSubgroup), which list-chats leaves out:
        the replies to an announcement are offered only there."""
        flag = info.get("defaultSubgroup")
        chat = getattr(self, "chats", {}).get(jid)
        if not isinstance(flag, bool) or not isinstance(chat, dict):
            return
        group_meta = chat.get("groupMetadata")
        if not isinstance(group_meta, dict):
            group_meta = chat["groupMetadata"] = {}
        group_meta["defaultSubgroup"] = flag

    def _remember_group_send_perms(self, jid: str, info: dict) -> None:
        """group-info says who may send (announce) and who the admins are.
        Only WPPConnect's list-chats carries that (groupMetadata); on Neonize
        a group closed to members was known only after a notice that its
        setting changed, so its message field stayed open. Opening a group
        asks for group-info, so the field now follows from there too."""
        if not isinstance(info.get("announce"), bool):
            return
        # The verdict the composer reads (an expired one is no verdict), and a
        # new one counts as a change even when its answer is the same: it was
        # written with a fresh time and must be saved.
        previous = dict(unexpired_group_send_verdict(
            getattr(self, "_group_send_perms", {}).get(jid),
            time.time(), self._GROUP_SEND_PERMS_MAX_AGE_SECONDS) or {})
        current = self._record_group_send_perms(jid, {"groupMetadata": {
            "announce": info["announce"], "participants": info.get("participants") or []}})
        if current is None or (previous.get("announce") == current["announce"]
                               and previous.get("am_admin") == current["am_admin"]
                               and previous.get("t") == current.get("t")):
            return
        self._persist_group_send_perms()
        was_restricted = bool(previous.get("announce")) and not bool(previous.get("am_admin"))
        now_restricted = bool(current["announce"]) and not bool(current["am_admin"])
        cp = getattr(self, "conversations_panel", None)
        if cp is not None and now_restricted != was_restricted:
            wx.CallAfter(cp.refresh_composer_permissions, jid, bool(previous))

    def get_group_info_recent(self, jid: str, max_age: float = 5.0) -> dict:
        """get_group_info(), unless a non-empty answer for `jid` is younger
        than `max_age` seconds. Opening a group starts two background threads
        (the data note and the @mention participants) that both need it; the
        lock makes the second one wait for the first instead of sending a
        second GET /group-info."""
        with _GROUP_INFO_GUARD:
            if len(_GROUP_INFO_LOCKS) > _GROUP_INFO_LOCKS_MAX:
                for key in [k for k, v in _GROUP_INFO_LOCKS.items() if not v.locked()]:
                    del _GROUP_INFO_LOCKS[key]
            lock = _GROUP_INFO_LOCKS.setdefault(jid, threading.Lock())
        with lock:
            with _GROUP_INFO_GUARD:
                cache = self.__dict__.setdefault("_group_info_recent", {})
                hit = cache.get(jid)
            if hit and time.monotonic() - hit[0] < max_age:
                return hit[1]
            data = self.get_group_info(jid)
            # An answer without participants is a session still loading: the
            # mention fetch retries a few seconds later and must really ask.
            if isinstance(data, dict) and data.get("participants"):
                now = time.monotonic()
                with _GROUP_INFO_GUARD:
                    for key in [k for k, (t, _) in cache.items() if now - t >= max_age]:
                        del cache[key]
                    cache[jid] = (now, data)
            return data

    # ── Group ─────────────────────────────────────────────────────────────────

    def leave_group(self, jid: str, connection=None):
        """Return confirmation; UI changes belong to the caller on the UI thread."""
        server, port, token = connection or (self.wpp_server, self.wpp_port, self.token)
        url = f"{server}:{port}/api/{token}/leave-group"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        confirmed = False
        try:
            response = api_post(url, json={"groupId": jid}, headers=headers, timeout=10)
            body = response.json()
            confirmed = (response.status_code in (200, 201) and isinstance(body, dict)
                         and str(body.get("status", "")).lower() == "success")
        except Exception:
            pass
        if confirmed:
            # Outside the try: a fault while marking must not turn a leave
            # the server confirmed into "unconfirmed".
            self._set_group_left(jid, True)
            return True, ""
        return False, self.i18n.t("group_leave_unconfirmed")

    def create_group(self, name: str, participants: list) -> tuple:
        """
        Create a WhatsApp group with the given name and participant numbers.
        participants: list of phone number or JID strings (e.g. ["5511999999999@s.whatsapp.net", "63977983840477@lid"])
        Returns (True, GroupCreation) on confirmed creation, otherwise (False, message).
        """
        # Normalize participant JIDs for WPPConnect
        normalized_participants = []
        for p in participants:
            if "@" in p:
                p_norm = p.replace("@s.whatsapp.net", "@c.us")
                normalized_participants.append(p_norm)
            else:
                # Default to c.us for raw typed digits (phone numbers)
                normalized_participants.append(f"{p}@c.us")

        url = f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/create-group"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        payload = {
            "name":         name,
            "participants": normalized_participants,
        }
        try:
            r = api_post(url, json=payload, headers=headers, timeout=30)
            if r.status_code in (200, 201):
                result = created_group(r.json(), normalized_participants, self._group_member_aliases(normalized_participants))
                if result:
                    return True, result
        except Exception:
            pass
        return False, self.i18n.t("group_create_unconfirmed")

    def _group_member_aliases(self, requested: list) -> dict:
        """The other known identity (LID or phone) of each requested person:
        a group in LID addressing mode answers under the LID."""
        return member_aliases(requested, getattr(self, "_phone_to_lid", {}),
                              getattr(self, "_lid_to_phone", {}))

    def _learn_member_aliases(self, unknown: list, aliases: dict) -> dict:
        """Add the LID of each phone in `unknown` that has none yet, asked
        through check-number-status (resolve_typed_number keeps the mapping)."""
        aliases = dict(aliases)
        for jid in unknown:
            if jid in aliases or jid.endswith("@lid"):
                continue
            phone = resolve_typed_number(self, jid.split("@")[0])
            lid = getattr(self, "_phone_to_lid", {}).get(phone, "") if phone else ""
            if lid:
                aliases[jid] = [lid]
        return aliases

    def add_group_members(self, group_jid: str, participant_jids: list) -> tuple:
        """
        Add one or more participants to a group.
        Returns (True, "") on success, (False, error_message) on failure.

        HTTP 201 alone is not proof of membership. A 421 result is pending
        approval; an invite code alone is not proof an invitation was sent.
        """
        url = f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/add-participant-group"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        # groupController.ts's addParticipant() (upstream, unpatched) reads
        # req.body.phone — same field name remove/promote/demote already use
        # below via _group_participant_action(). This used to send
        # "participantId" instead, a field the controller never reads at
        # all, so phone came through as undefined and every add attempt
        # failed with a 500 inside contactToArray(undefined).
        payload = {
            "groupId": group_jid,
            "phone": [j.replace("@s.whatsapp.net", "@c.us") if "@" in j else f"{j}@c.us"
                      for j in participant_jids],
        }
        try:
            r = api_post(url, json=payload, headers=headers, timeout=15)
            if r.status_code not in (200, 201):
                return False, f"HTTP {r.status_code}: {r.text[:200]}"
            body = r.json()
            aliases = self._group_member_aliases(payload["phone"])
            outcomes = member_outcomes(body, payload["phone"], aliases)
            if any(state == "unknown" for _, state in outcomes):
                # The LID of a number WinZapp never saw in a message is not in
                # its maps yet: ask the engine, then read the answer again.
                aliases = self._learn_member_aliases(
                    [jid for jid, state in outcomes if state == "unknown"], aliases)
                outcomes = member_outcomes(body, payload["phone"], aliases)
            failures = member_failure_codes(body, payload["phone"], aliases)
            if failures:
                logging.info("[group-add] refused, codes=%s", sorted(set(failures.values())))
            # Message keys in display order; a refusal is explained by its code.
            keyed = {}
            for jid, state in outcomes:
                key = {"pending": "group_members_pending", "invitable": "group_members_invitable",
                       "unknown": "group_members_unconfirmed"}.get(state)
                if state == "failed":
                    key = refusal_key(failures.get(jid, ""))
                if key:
                    keyed.setdefault(key, []).append(jid)
            order = ["group_members_pending", "group_members_invitable"]
            order += [k for k in keyed if k not in order and k != "group_members_unconfirmed"]
            order.append("group_members_unconfirmed")
            parts = []
            for key in order:
                names = []
                for jid in keyed.get(key, ()):
                    contacts = getattr(self, "contacts", {})
                    contact = contacts.get(jid) or contacts.get(jid.replace("@c.us", "@s.whatsapp.net")) or {}
                    names.append(contact.get("name") or contact.get("pushName") or (
                        self.i18n.t("unknown_contact") if jid.endswith("@lid") else jid.split("@")[0]))
                if names:
                    parts.append(self.i18n.t(key).format(names=", ".join(names)))
            ok = bool(outcomes) and all(state in ("added", "pending") for _, state in outcomes)
            return ok, " ".join(parts) or ("" if ok else self.i18n.t("group_result_unconfirmed"))
        except Exception:
            return False, self.i18n.t("group_result_unconfirmed")

    def _group_participant_action(self, endpoint: str, group_jid: str, participant_jids: list) -> tuple:
        """Shared POST for remove/promote/demote-participant-group — all
        three take the same {groupId, phone} shape."""
        url = f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/{endpoint}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        payload = {
            "groupId": group_jid,
            "phone": [j if "@" in j else f"{j}@c.us" for j in participant_jids],
        }
        try:
            r = api_post(url, json=payload, headers=headers, timeout=15)
            if r.status_code in (200, 201):
                return True, ""
            return False, f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as exc:
            return False, str(exc)

    def remove_group_members(self, group_jid: str, participant_jids: list) -> tuple:
        """Remove one or more participants from a group.
        Returns (True, "") on success, (False, error_message) on failure."""
        result = self._group_participant_action("remove-participant-group", group_jid, participant_jids)
        if result[0]:
            self._note_own_removal(group_jid, participant_jids)
        return result

    def promote_group_members(self, group_jid: str, participant_jids: list) -> tuple:
        """Promote one or more participants to group admin."""
        return self._group_participant_action("promote-participant-group", group_jid, participant_jids)

    def demote_group_members(self, group_jid: str, participant_jids: list) -> tuple:
        """Demote one or more participants from group admin."""
        return self._group_participant_action("demote-participant-group", group_jid, participant_jids)

    def set_group_subject(self, group_jid: str, title: str) -> tuple:
        """Change a group's name/subject. Returns (True, "") or (False, error)."""
        url = f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/group-subject"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        payload = {"groupId": group_jid, "title": title}
        try:
            r = api_post(url, json=payload, headers=headers, timeout=15)
            if r.status_code in (200, 201):
                return True, ""
            return False, f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as exc:
            return False, str(exc)

    def set_group_description(self, group_jid: str, description: str) -> tuple:
        """Change a group's description. Returns (True, "") or (False, error)."""
        url = f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/group-description"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        payload = {"groupId": group_jid, "description": description}
        try:
            r = api_post(url, json=payload, headers=headers, timeout=15)
            if r.status_code in (200, 201):
                return True, ""
            return False, f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as exc:
            return False, str(exc)
