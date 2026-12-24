"""ForwardingMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

import logging
import threading
import time
import wx
from core import media_failure
from core.utils import append_selected_marker, contact_dedup_key
from ui.dialogs.contact_list_picker import build_own_contact_rows
from ui.debounced_search import bind_debounced_search
from core.link_preview import message_link_preview
from ui.conversation_panel.text_helpers import message_caption
from ui.conversation_panel.forward_limit import (
    FORWARD_MAX_TARGETS,
    can_select_all,
    can_toggle,
    targets_within_limit,
)
from ui.conversation_panel.forward_targets import chosen_targets, hidden_names
from ui.conversation_panel.selection_rules import (
    toggle_jid_selection,
    visible_jid_selected,
)
from core.type_ahead_controls import TypeAheadListBox


def focus_first_result(event, lst) -> bool:
    """Down arrow in the forward dialog's search field: focus the first row.

    Returns True when the key was handled. An empty list swallows the key
    too, like the conversations search; any other key is left to the field.
    """
    if event.GetKeyCode() != wx.WXK_DOWN:
        event.Skip()
        return False
    if lst.GetCount() > 0:
        lst.SetFocus()
        lst.SetSelection(0)
    return True


def forward_outcome(i18n, forwarded: int, failed_names, target_count: int,
                    reason_key: str = ""):
    """What to tell the user once a forward is over: (kind, text).

    "failed" names what did not go through and is spoken with the error
    sound, as before. "done" is the confirmation, spoken through the
    screen-reader funnel and nothing more: the forward happens in the
    background and its copy lands in another chat, so without it nothing at
    all told the user it had worked — but a box with an OK button for good
    news is a window to dismiss before getting on with the conversation. None
    when nothing was attempted (every message was skipped). `reason_key`: the
    sentence that says why, when the engine told (core/media_failure.py).
    """
    failed_names = sorted(failed_names or ())
    if failed_names:
        text = i18n.t("forward_failed") if target_count == 1 else i18n.t(
            "forward_failed_multiple").format(names=", ".join(failed_names))
        return "failed", f"{text}. {i18n.t(reason_key)}" if reason_key else text
    if forwarded <= 0:
        return None, ""
    if forwarded == 1:
        return "done", i18n.t("forward_done")
    return "done", i18n.t("forward_done_multiple").format(count=forwarded)


class ForwardingMixin:
    """Forwarding messages to other chats.
    """

    @staticmethod
    def _forward_target_chats(mw) -> tuple:
        """All chats offerable as a forward target: the main (non-archived)
        conversations_panel's own chats_list/chat_names, plus every archived
        chat from the separate ArchivedConversationsPanel that isn't already
        in that list, plus every saved contact no chat in either list
        covers. conversations_panel.chats_list alone only ever holds
        non-archived chats, so forwarding used to silently exclude every
        archived chat (not just groups) as a target — and a contact the
        user never opened a chat with was unreachable from this dialog
        entirely, even though the "Nova conversa" picker knows them."""
        panel     = mw.conversations_panel
        all_chats = list(panel.chats_list)
        all_names = list(panel.chat_names)
        seen_jids = {c.get("remoteJid", "") for c in all_chats}
        arch_panel = getattr(mw, "archived_conversations_panel", None)
        if arch_panel is not None:
            for chat, name in zip(arch_panel.chats_list, arch_panel.chat_names):
                jid = chat.get("remoteJid", "")
                if jid and jid not in seen_jids:
                    seen_jids.add(jid)
                    all_chats.append(chat)
                    all_names.append(name)
        ForwardingMixin._append_chatless_contacts(mw, all_chats, all_names)
        return all_chats, all_names

    @staticmethod
    def _append_chatless_contacts(mw, all_chats, all_names):
        """Append one forward target per saved contact that no chat in
        *all_chats* already covers, in place.

        Rows come from the shared build_own_contact_rows() — the same
        legitimacy rules as every other contact picker (saved contacts
        only, no group-presence junk, no unbridged @lids, one row per
        person via contact_dedup_key() across @lid/@c.us/@s.whatsapp.net
        and the Brazilian 8/9-digit mobile variant), so "what is a
        pickable contact" cannot drift between dialogs. A contact whose
        chat exists under any JID variant is skipped: the chat is already
        a target, and forward_message() resolves the JID for sending.

        Locked chats stay out of the forward dialog — that is the vault's
        promise — so a contact whose only chat is locked is skipped too
        rather than reappearing here by name.
        """
        seen_keys = {
            contact_dedup_key(mw, c.get("remoteJid", ""))
            for c in all_chats if c.get("remoteJid")
        }
        locked_rows = getattr(mw, "_locked_chat_rows", None) or ([], [])
        for locked in locked_rows[0]:
            jid = locked.get("remoteJid", "")
            if jid:
                seen_keys.add(contact_dedup_key(mw, jid))
        for name, _phone, entry in build_own_contact_rows(mw):
            jid = entry.get("remoteJid", "")
            key = contact_dedup_key(mw, jid) if jid else ""
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            all_chats.append(entry)
            all_names.append(name)

    def _on_menu_forward(self, msg: dict, msgs_list: list = None):
        """Open a conversation-picker dialog and forward to the chosen chats.

        Forwards *msg* alone, or every message in *msgs_list* when a mass
        forward supplied one. System events (group notices) are dropped from
        the batch rather than aborting it — one accidentally-selected join
        notice must not cost the user the whole selection — and only a batch
        left with nothing at all is refused outright.
        """
        msgs_to_forward = [m for m in (msgs_list or [msg]) if not self._is_system_event(m)]
        if not msgs_to_forward:
            self._reject_system_event_action(msg)
            return
        mw   = self.main_window
        i18n = mw.i18n
        dlg_label = (
            i18n.t("forward_selected_messages_title") if len(msgs_to_forward) > 1
            else i18n.t("forward_message")
        )

        # ── Collect available conversations ───────────────────────────────────
        all_chats, all_names = self._forward_target_chats(mw)
        if not all_chats:
            return

        # ── Build a simple picker dialog ──────────────────────────────────────
        dlg = wx.Dialog(
            self,
            title=dlg_label,
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            size=(400, 480),
        )
        p     = wx.Panel(dlg)
        vsz   = wx.BoxSizer(wx.VERTICAL)

        vsz.Add(
            wx.StaticText(p, label=i18n.t("forward_search_label")),
            0, wx.LEFT | wx.TOP | wx.RIGHT, 6,
        )
        search_field = wx.TextCtrl(p, style=wx.TE_PROCESS_ENTER)
        search_field.SetHint(i18n.t("search_conversations"))
        vsz.Add(search_field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        lst = TypeAheadListBox(p, choices=all_names, style=wx.LB_SINGLE)
        vsz.Add(lst, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        vsz.Add(
            wx.StaticText(p, label=i18n.t("forward_multiselect_hint").format(
                count=FORWARD_MAX_TARGETS)),
            0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6,
        )

        # Offered as soon as ANY message in the batch carries a caption, not
        # just the first one — the first is simply whichever row the mass
        # forward happened to hand over, and keying the offer on it hid the
        # checkbox (silently dropping every other caption) whenever that row
        # was a plain text message.
        chk_keep_caption = None
        if any(message_caption(m) for m in msgs_to_forward):
            chk_keep_caption = wx.CheckBox(p, label=i18n.t("forward_keep_caption"))
            chk_keep_caption.SetValue(True)
            vsz.Add(chk_keep_caption, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        # Offered when ANY message of the batch carries a link preview, for
        # the same reason as the caption box above. It starts as Settings >
        # Interface > Messages says (on by default).
        chk_keep_preview = None
        if any(message_link_preview(m) for m in msgs_to_forward):
            chk_keep_preview = wx.CheckBox(p, label=i18n.t("forward_keep_link_preview"))
            chk_keep_preview.SetValue(self._forward_keep_link_preview_default())
            vsz.Add(chk_keep_preview, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        # ── Selection state ──────────────────────────────────────────────────
        # lst is a single-selection wx.ListBox: native selection is only ever
        # "which row has keyboard focus", exactly like messages_list/
        # conversations_list's GetFocusedItem() elsewhere in this file. The
        # actual multi-select the mass forward acts on lives entirely in this
        # plain set, keyed by jid — mirroring self.selected_messages/
        # self.selected_chats, including the sound event, the "selected"/
        # "unselected"/"all_selected"/"all_unselected" announcements, and the
        # append/prepend "selected" text marker (selected_announcement_position
        # setting) — see _select_message_at()/_on_messages_list_key_down() for
        # the pattern this mirrors.
        #
        # An earlier version used wx.LB_EXTENDED instead, with its own native
        # multi-selection driven by hand through raw Win32 messages (so plain
        # Up/Down and letter type-ahead — which natively collapse an extended
        # selection to whatever row they land on — could be remapped to leave
        # it alone). That meant two independent copies of "what's selected"
        # that could drift out of sync with each other, reported live as
        # "comportamentos estranhos". LB_SINGLE removes the native multi-select
        # entirely, so arrows and type-ahead are simply left at their default
        # native behavior (event.Skip()) — there is nothing left for them to
        # collide with, and nothing custom left to keep in sync.
        selected_jids = set()

        def _jid_at(idx):
            if 0 <= idx < len(_filtered_chats):
                return _filtered_chats[idx].get("remoteJid", "")
            return ""

        def _row_text(idx):
            name = _filtered_names[idx] if idx < len(_filtered_names) else ""
            jid = _jid_at(idx)
            is_selected = bool(jid) and jid in selected_jids
            position = mw.settings.get("user_interface", {}).get(
                "selected_announcement_position", "end"
            )
            return append_selected_marker(name, i18n.t("selected_suffix"), position, is_selected)

        def _refresh_row(idx):
            if 0 <= idx < lst.GetCount():
                lst.SetString(idx, _row_text(idx))

        def _warn_limit():
            """The sixth chat is refused with an alert, never trimmed: the
            alert is a dialog (read by the screen reader, dismissed with
            Enter), and nothing was selected by the refused key."""
            wx.MessageBox(
                i18n.t("forward_limit_reached").format(count=FORWARD_MAX_TARGETS),
                i18n.t("forward_message"),
                wx.OK | wx.ICON_WARNING,
                dlg,
            )

        def _on_listbox_select(event):
            # Fires for any NATIVE focus change (arrow keys, letter
            # type-ahead, mouse click) — never for the SetSelection() calls
            # this dialog makes itself below, which is exactly the split
            # that's wanted: landing on a row already in selected_jids gets
            # the same audible cue selection_sound gives everywhere else,
            # without this dialog having to reimplement arrow/type-ahead
            # navigation by hand to get it.
            jid = _jid_at(lst.GetSelection())
            if jid and jid in selected_jids:
                self.selection_sound.play()
            event.Skip()

        lst.Bind(wx.EVT_LISTBOX, _on_listbox_select)

        def _selection_visible():
            """Whether any selected contact is among the rows listed right
            now — this dialog's search box rebinds _filtered_chats, and
            selected_jids survives it. Everything here derives the selection
            mode from this, gate and announcement alike."""
            return visible_jid_selected(
                selected_jids, (_jid_at(i) for i in range(lst.GetCount())))

        def _toggle_at(row):
            """Toggle the contact on *row*, exactly as Ctrl+Space always has —
            shared with plain Space once a selection exists (issue #99).

            Returns whether anything was toggled, so plain Space can hand the
            key back instead of dying on a row with no jid (an empty search
            result focuses nothing at all). Ctrl+Space ignores it and keeps
            swallowing the key, as it always has.
            """
            jid = _jid_at(row)
            if not jid:
                return False
            if not can_toggle(selected_jids, jid):
                _warn_limit()
                return True
            was_active = _selection_visible()
            # The set bookkeeping is the pure helper's; its own was_active is
            # the raw-set answer, which is the one this dialog must not use.
            now_selected, _ = toggle_jid_selection(selected_jids, jid)
            _refresh_row(row)
            if now_selected:
                self.selection_sound.play()
            mw.output(
                self._selection_mode_announcement(
                    i18n.t("selected" if now_selected else "unselected"),
                    was_active, _selection_visible()),
                interrupt=True)
            return True

        def _on_list_key_down(event):
            from ui.shortcut_bindings import command_key_event
            event = command_key_event(self, 'chat_selection', event)
            key   = event.GetKeyCode()
            ctrl  = event.ControlDown()
            shift = event.ShiftDown()
            count = lst.GetCount()
            focus = lst.GetSelection()

            if shift and key in (wx.WXK_DOWN, wx.WXK_NUMPAD_DOWN):
                target = (focus + 1) if focus >= 0 else 0
                if target < count:
                    jid = _jid_at(target)
                    if jid and not can_toggle(selected_jids, jid):
                        _warn_limit()
                        return
                    lst.SetSelection(target)
                    if jid and jid not in selected_jids:
                        was_active = _selection_visible()
                        selected_jids.add(jid)
                        _refresh_row(target)
                        self.selection_sound.play()
                        mw.output(
                            self._selection_mode_announcement(
                                i18n.t("selected"), was_active, _selection_visible()),
                            interrupt=True)
                return

            if shift and key in (wx.WXK_HOME, wx.WXK_NUMPAD_HOME, wx.WXK_END, wx.WXK_NUMPAD_END):
                to_end = key in (wx.WXK_END, wx.WXK_NUMPAD_END)
                if count > 0:
                    focus0 = focus if focus >= 0 else 0
                    lo, hi = (focus0, count - 1) if to_end else (0, focus0)
                    if not can_select_all(
                            selected_jids, (_jid_at(i) for i in range(lo, hi + 1))):
                        _warn_limit()
                        return
                    was_active = _selection_visible()
                    newly = []
                    for i in range(lo, hi + 1):
                        jid = _jid_at(i)
                        if jid and jid not in selected_jids:
                            selected_jids.add(jid)
                            newly.append(i)
                    target = count - 1 if to_end else 0
                    lst.SetSelection(target)
                    for i in newly:
                        _refresh_row(i)
                    if newly:
                        self.selection_sound.play()
                        mw.output(
                            self._selection_mode_announcement(
                                i18n.t("selected"), was_active, _selection_visible()),
                            interrupt=True)
                return

            if ctrl and shift and key == wx.WXK_SPACE:
                # Select every contact, or clear the selection if everything
                # is already selected.
                row_jids = [_jid_at(i) for i in range(count)]
                real_jids = [j for j in row_jids if j]
                all_selected = bool(real_jids) and all(j in selected_jids for j in real_jids)
                if not all_selected and not can_select_all(selected_jids, real_jids):
                    _warn_limit()
                    return
                was_active = _selection_visible()
                for i, jid in enumerate(row_jids):
                    if not jid:
                        continue
                    if all_selected:
                        selected_jids.discard(jid)
                    else:
                        selected_jids.add(jid)
                    _refresh_row(i)
                if real_jids:
                    if not all_selected:
                        self.selection_sound.play()
                    mw.output(
                        self._selection_mode_announcement(
                            i18n.t("all_unselected" if all_selected else "all_selected"),
                            was_active, _selection_visible()),
                        interrupt=True)
                return

            if ctrl and not shift and key == wx.WXK_SPACE:
                _toggle_at(focus)
                return

            # Plain Space keeps selecting once a selection the user can SEE
            # exists (issue #99); with nothing selected — or with every
            # selected contact hidden by the search box — it stays the native
            # key it always was, and so it does when the toggle itself refuses
            # (an empty search result focuses no row at all).
            if (key == wx.WXK_SPACE and not ctrl and not shift
                    and self._selection_mode_enabled() and _selection_visible()):
                if _toggle_at(focus):
                    return

            event.Skip()  # Arrows, letter type-ahead, everything else: native behavior

        lst.Bind(wx.EVT_KEY_DOWN, _on_list_key_down)

        btn_sizer  = wx.StdDialogButtonSizer()
        ok_btn     = wx.Button(p, wx.ID_OK,     label=i18n.t("forward_message"))
        cancel_btn = wx.Button(p, wx.ID_CANCEL, label=i18n.t("cancel"))
        btn_sizer.AddButton(ok_btn)
        btn_sizer.AddButton(cancel_btn)
        btn_sizer.Realize()
        vsz.Add(btn_sizer, 0, wx.EXPAND | wx.ALL, 6)

        p.SetSizer(vsz)
        dlg_sz = wx.BoxSizer(wx.VERTICAL)
        dlg_sz.Add(p, 1, wx.EXPAND)
        dlg.SetSizer(dlg_sz)
        dlg.Layout()

        # Filter list as user types
        _filtered_chats = list(all_chats)
        _filtered_names = list(all_names)

        # Every chat of the dialog, whatever the search shows.
        all_rows = [(c.get("remoteJid", ""), n) for c, n in zip(all_chats, all_names)]
        _told_hidden = []

        def _tell_hidden_selection():
            """Says which marked chats the search is not showing, once per
            change: they still receive the message."""
            nonlocal _told_hidden
            hidden = hidden_names(all_rows, selected_jids,
                                  (_jid_at(i) for i in range(len(_filtered_chats))))
            if hidden and hidden != _told_hidden:
                mw.output(i18n.t("forward_hidden_selected").format(names=", ".join(hidden)))
            _told_hidden = hidden

        def _on_search(event):
            nonlocal _filtered_chats, _filtered_names
            q = search_field.GetValue().strip().lower()
            if q:
                pairs = [(c, n) for c, n in zip(all_chats, all_names)
                         if q in n.lower()]
            else:
                pairs = list(zip(all_chats, all_names))
            _filtered_chats = [c for c, _ in pairs]
            _filtered_names = [n for _, n in pairs]
            # Re-rendered with the "selected" marker for whichever of these
            # are still in selected_jids — that set is keyed by identity, so
            # a search that narrows/widens the visible rows doesn't reset it
            # the way it would if selection lived in the native widget.
            lst.Set([_row_text(i) for i in range(len(_filtered_names))])
            if _filtered_names:
                # Focus only — does not itself add to selected_jids, so
                # confirming right away without ever pressing Ctrl+Space
                # falls through to the "nothing selected -> use the focused
                # item" behavior below rather than silently forwarding to
                # whatever the search happened to focus first.
                lst.SetSelection(0)
            _tell_hidden_selection()

        _search_debouncer = bind_debounced_search(
            search_field, lambda: _on_search(None))

        def _on_search_key(event):
            if event.GetKeyCode() == wx.WXK_DOWN:
                _search_debouncer.flush()
            focus_first_result(event, lst)

        search_field.Bind(wx.EVT_KEY_DOWN, _on_search_key)
        if all_names:
            lst.SetSelection(0)
        ok_btn.SetDefault()

        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return

        targets = chosen_targets(all_rows, selected_jids, _jid_at(lst.GetSelection()))
        dlg.Destroy()
        if not targets:
            return
        # The dialog never lets more than the limit be selected; this is the
        # second lock, in case any path to the list ever lets one through.
        if not targets_within_limit(targets):
            wx.MessageBox(
                i18n.t("forward_limit_reached").format(count=FORWARD_MAX_TARGETS),
                i18n.t("forward_message"), wx.OK | wx.ICON_WARNING, self)
            return

        # Uses WPP.chat.forwardMessagesV2 server-side (main_window.forward_message),
        # which forwards the actual message as WhatsApp does — media, documents,
        # audio, captions, etc. all come through, unlike re-extracting the text
        # and sending it as a brand-new message. The forwarded copy arrives back
        # through the normal WebSocket echo, same as any other outgoing message.
        keep_captions = chk_keep_caption.GetValue() if chk_keep_caption else False
        keep_previews = chk_keep_preview.GetValue() if chk_keep_preview else False

        threading.Thread(
            target=self._forward_batch,
            args=(msgs_to_forward, targets, keep_captions, keep_previews),
            daemon=True, name="forwarding-forward_batch",
        ).start()

    #: Pause between two messages of one batch — see _forward_batch().
    _FORWARD_GAP_SECONDS = 0.4
    #: A batch still running after this long says so once: a file WhatsApp no
    #: longer has is asked from the phone, which can take a minute.
    _FORWARD_SLOW_SECONDS = 8

    def _forward_keep_link_preview_default(self) -> bool:
        """How the "keep link previews" box starts: Settings > Interface >
        Messages, on unless turned off."""
        return bool(self.main_window.settings.get("user_interface", {}).get(
            "forward_keep_link_preview", True
        ))

    def _forward_batch(self, msgs_to_forward: list, targets: list, keep_captions: bool,
                       keep_previews: bool = False):
        """Worker thread: forward every message to every target, then say how
        it went (forward_outcome())."""
        mw = self.main_window
        if not targets_within_limit(targets):
            # Nothing is sent, not even to the first five: a batch this wide
            # is the mass send WhatsApp bans accounts for.
            logging.error("[forward] refused: %d targets, limit is %d",
                          len(targets), FORWARD_MAX_TARGETS)
            wx.CallAfter(mw.error_sound.play)
            wx.CallAfter(mw.output, mw.i18n.t("forward_limit_reached").format(
                count=FORWARD_MAX_TARGETS))
            return
        slow = threading.Timer(self._FORWARD_SLOW_SECONDS, lambda: wx.CallAfter(
            mw.output, mw.i18n.t("forward_still_running")))
        slow.daemon = True
        slow.start()
        try:
            forwarded, failed_names, reasons = self._forward_each(
                msgs_to_forward, targets, keep_captions, keep_previews)
        except Exception as exc:
            # whatever it was, the user is told that the batch did not finish
            logging.error("[forward] batch ended by %s", type(exc).__name__)
            wx.CallAfter(mw.error_sound.play)
            wx.CallAfter(mw.output, mw.i18n.t("forward_failed"))
            return
        finally:
            slow.cancel()

        # one reason for everything that failed, or none is said
        reason = reasons.pop() if len(reasons) == 1 else ""
        kind, text = forward_outcome(
            mw.i18n, forwarded, failed_names, len(targets),
            "" if reason == media_failure.GENERIC_KEY else reason)
        if kind == "failed":
            wx.CallAfter(mw.error_sound.play)
            wx.CallAfter(mw.output, text)
        elif kind == "done":
            # Spoken, not shown: no window to dismiss. It works with WinZapp in
            # the tray too, since speech does not depend on a focused window.
            # Not interrupting: the user has gone on to something else by the
            # time a batch of several messages ends, and cutting off what they
            # are listening to for "sent" is worse than waiting for it.
            wx.CallAfter(mw.output, text)

    def _forward_each(self, msgs_to_forward: list, targets: list, keep_captions: bool,
                      keep_previews: bool):
        """Send every message to every target: (messages tried, names that
        failed, why they failed)."""
        failed_names = set()
        reasons = set()
        forwarded = 0
        for i, m in enumerate(msgs_to_forward):
            # A short gap between messages when forwarding several at
            # once: back-to-back forwardMessagesV2 calls with no pause
            # are the trigger for the transient failure forward_message()
            # retries against (see its own comment) — spacing them out
            # here means most of the time the retry never has to fire.
            if i > 0:
                time.sleep(self._FORWARD_GAP_SECONDS)
            msg_key = m.get("key", {}) or {}
            source_jid = msg_key.get("remoteJid") or (self.conversation.get("remoteJid", "") if self.conversation else "")
            if not source_jid or not msg_key.get("id"):
                continue
            # Decided per message, never once for the batch: the
            # caption-preserving path is a media resend, so handing it a
            # plain text message (which a mass forward mixes in freely)
            # would push that message through the media call.
            keep = keep_captions and bool(message_caption(m))
            f_names = self._forward_message_to_targets(
                m, targets, keep_caption=keep, source_jid_override=source_jid,
                keep_link_preview=keep_previews,
            )
            failed_names.update(f_names)
            if f_names:
                reasons.add(media_failure.failure_key(m))
            forwarded += 1
        return forwarded, failed_names, reasons

    def _forward_message_to_targets(self, msg: dict, targets: list, keep_caption: bool = False,
                                    source_jid_override: str = "", keep_link_preview: bool = False) -> list:
        """Forward one message to each (jid, name) pair in *targets*, one at
        a time — so one failing recipient (e.g. a stale JID) doesn't abort
        delivery to the rest.

        keep_caption applies to THIS message and must already account for
        whether it actually carries a caption (see message_caption()) — it is
        not a batch-wide flag: the True branch is a media resend and would
        misroute a plain text message.
        """
        mw = self.main_window
        failed = []
        msg_key = msg.get("key", {}) or {}
        source_jid = source_jid_override or msg_key.get("remoteJid") or ""
        # what is read below is why THIS forward failed, not an earlier try
        media_failure.note(msg_key.get("id", ""), "")

        for position, (jid, name) in enumerate(targets):
            try:
                if keep_caption:
                    success = mw.resend_media_message_with_caption(msg, jid)
                else:
                    success = mw.forward_message(
                        source_jid, msg_key, jid, source_msg=msg,
                        keep_link_preview=keep_link_preview)
            except Exception as exc:
                # an end nobody foresaw is a failure to announce, never a
                # silent end of the whole batch
                logging.error("[forward] failed with %s", type(exc).__name__)
                success = False
            if not success:
                failed.append(name)
                if media_failure.noted(msg):
                    # the file itself cannot be had: the phone would be asked
                    # again, for half a minute, for each of the others
                    failed.extend(other for _, other in targets[position + 1:])
                    break
        return failed
