"""MessageLocateMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Finding the row of one message by its id in the open conversation, wherever the
request came from (a bookmark, a notification). One place, so the rules are the
same for all of them: the id is the identity, never a row number; a message
older than the loaded page is read from the account database in the background
and added to the list; a result that arrives after the user moved on is dropped.
"""

import logging
import threading

import wx

from core.pending_delete_reads import stored_message


_GUARD = threading.Lock()      # guards two tiny fields of whichever panel asks


class MessageLocateMixin:
    def locate_message_row(self, jid: str, msg_id: str, still_wanted, done) -> None:
        """Find *msg_id* in the open conversation *jid* and call ``done(index,
        failed)`` on the UI thread: the row index, or -1 when the message is
        gone (``failed`` False) or could not be read (``failed`` True).

        A row already in the list is answered at once, unasked. After a read,
        *still_wanted* is asked, and ``done`` is not called at all when it says
        no, when another lookup has been started since, when the conversation is
        no longer *jid* or the app is closing."""
        mw = self.main_window
        # Any lookup, answered at once or not, overtakes one still waiting.
        self._locate_ticket = ticket = object()
        idx = self._find_index_by_msg_id(msg_id)
        if idx >= 0 or getattr(mw, "db", None) is None:
            done(idx, False)
            return
        forms = tuple(getattr(mw, "_jid_address_forms", lambda j: (j,))(jid))

        def finish(message, failed):
            if (getattr(self, "_locate_ticket", None) is not ticket
                    or getattr(mw, "_shutting_down", False)
                    or (self.conversation or {}).get("remoteJid") != jid
                    or not still_wanted()):
                return
            if failed:
                done(-1, True)
                return
            index = self._find_index_by_msg_id(msg_id)
            if index < 0 and message and not message.get("isDeleted"):
                index = self._resident_message_index(message)
            done(index, False)

        def read(job):
            address_forms, wanted_id, answer = job
            try:
                for address in address_forms:
                    message = stored_message(mw, address, wanted_id)
                    if message:
                        break
                else:
                    message = None
            except Exception as exc:
                logging.warning("[message_locate] reading the message failed (%s)",
                                type(exc).__name__)
                wx.CallAfter(answer, None, True)
            else:
                wx.CallAfter(answer, message, False)

        # One reader per panel, and only the newest request waits for it: a
        # stalled database must not gain a thread per click. The older answers
        # would be dropped by the ticket anyway.
        with _GUARD:
            self._locate_waiting = (forms, msg_id, finish)
            if getattr(self, "_locate_running", False):
                return
            self._locate_running = True

        def work():
            try:
                while True:
                    with _GUARD:
                        job, self._locate_waiting = self._locate_waiting, None
                        if job is None:
                            self._locate_running = False
                            return
                    read(job)
            except BaseException:
                with _GUARD:
                    self._locate_running = False
                raise

        try:
            threading.Thread(target=work, daemon=True, name="message-locate-read").start()
        except BaseException:
            with _GUARD:                     # no thread to read: the next request may try again
                self._locate_running = False
                self._locate_waiting = None
            raise

    # -- focusing the message a notification stands for -------------------------

    def _set_message_focus_request(self, jid: str, msg_id: str) -> None:
        """What the next opening of *jid* has to end on. One request at a time:
        every opening replaces the last, so a request never outlives its visit."""
        self._message_focus_request = (
            {"jid": jid, "id": msg_id, "state": "waiting"} if msg_id else None)

    def _schedule_open_focus(self, take_focus, focus_message_id, focus_list, focus_field) -> None:
        """Queue the last step of a fresh opening: the asked-for message, or
        *focus_list* / *focus_field* as Settings decides."""
        if not take_focus:
            return
        if focus_message_id:
            # The opening marks the chat read itself: focus on the notified
            # message, which can sit below the unread separator, must not start
            # a second mark-as-read.
            self._unread_sep_marked_read = True
        wx.CallAfter(self._focus_after_open,
                     focus_list if self._open_focus_target() == "messages_list" else focus_field)

    def _focus_after_open(self, generic) -> None:
        """Last step of opening a conversation: on the requested message when one
        was asked for, otherwise ``generic()`` (the message field or the list, as
        Settings > User Interface decides). Both openings (a conversation just
        opened and one already open) end here, and only the first call of a
        request does the work."""
        request = getattr(self, "_message_focus_request", None)
        jid = (self.conversation or {}).get("remoteJid", "")
        if not request or request["jid"] != jid:
            generic()
            return
        if request["state"] != "waiting":
            return
        request["state"] = "locating"   # kept to the end: a second call does not move focus again

        # Where the keyboard is while the lookup waits. The user pressing a key
        # that moves it (Tab, an arrow into another control, Escape) is a newer,
        # deliberate choice: the late answer then leaves focus alone.
        # (None: the window has no focus yet, e.g. coming back from the tray, and
        # wx may still give it one of its own: nothing to compare against.)
        origin = self._current_focus()
        # Typing, or moving within the list, is such a choice too.
        place = self._place_in_control(origin)

        def wanted():
            return (getattr(self, "_message_focus_request", None) is request
                    and (self.conversation or {}).get("remoteJid") == jid
                    and (origin is None or (self._current_focus() is origin
                                            and self._place_in_control(origin) == place))
                    and self._focus_is_in_this_window())

        def finish(index, failed):
            if index >= 0:
                # The user did not read past the unread separator, WinZapp put
                # focus below it: the next message still adds to that separator
                # instead of moving it and starting again at 1.
                read_past = getattr(self, "_sep_anchors_read_position", False)
                self._focus_message_row(index)
                self._sep_anchors_read_position = read_past
            else:
                generic()       # gone or unreadable: no other message stands in for it

        self.locate_message_row(jid, request["id"], wanted, finish)

    def _current_focus(self):
        try:
            return wx.Window.FindFocus()
        except Exception:
            return None

    def _place_in_control(self, control):
        """What a key pressed in *control* changes: the text of the message
        field, the focused row of the messages list."""
        try:
            if control is None:
                return None
            if control is self.message_field:
                return control.GetValue()
            if control is self.messages_list:
                return control.GetFocusedItem()
        except Exception:
            pass
        return None

    def _focus_is_in_this_window(self) -> bool:
        """False once the user is in another window of the app (a dialog) —
        a late answer must not take the keyboard from there."""
        try:
            focused = wx.Window.FindFocus()
            return focused is None or focused.GetTopLevelParent() is self.GetTopLevelParent()
        except Exception:
            return True
