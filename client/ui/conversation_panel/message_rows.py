"""MessageRowsMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Writing the open conversation's rows into ``messages_list`` without clearing
it on refresh.

A native ListView row is one MSAA object. ``DeleteAllItems()`` followed by
re-``Append()``ing every row hands the screen reader a brand-new list, and
putting focus back on the row the user was sitting on re-announces it even
though nothing about it changed — the "NVDA reads the focused message again,
for no reason" bug. It cannot be made quiet (see
docs/traps/screen-reader-speech.md), so the rebuild must not happen: every
write goes through ``_sync_message_rows()``, which deletes and inserts only the
rows that really differ and rewrites a row's text only when the text differs.
A row that did not change — the focused one above all — is not touched.
"""

import datetime
import logging
import sys
import time

from core.link_preview_reading import reading_options
from core.list_row_diff import consecutive_runs, plan_row_diff
from core.message_id_index import RowReads, build_id_index
from ui.conversation_panel.list_bulk import write_rows_deleted
from ui.conversation_panel.row_punctuation import row_pauses
from ui.conversation_panel.typing_row import message_row_count, typing_row_shown

# SysListView32 hands back at most this many UTF-16 units from GetItemText(),
# whatever was stored (measured on a real ListCtrl: 511; an emoji outside the
# BMP counts as two). See ConversationsPanel._LIST_CTRL_TEXT_LIMIT.
_LIST_CTRL_TEXT_UNITS = 511


def row_text_unchanged(shown: str, wanted: str, limit: int = _LIST_CTRL_TEXT_UNITS) -> bool:
    """Whether a row already shows *wanted*, given that *shown* is what
    GetItemText() returned for it.

    Plain equality is wrong for a long row: the control truncates what it
    reports, so a message of a few hundred characters never equals its own
    rendered line, and every refresh would rewrite it — a name change on the
    focused row, which NVDA reads, the very thing this module exists to avoid.
    A row longer than the limit is therefore compared on the part the control
    can report (minus its last unit, which may be half of a surrogate pair).
    """
    if shown == wanted:
        return True
    wanted_units = wanted.encode("utf-16-le", "surrogatepass")
    if len(wanted_units) // 2 <= limit:
        return False                    # fully reportable, and it differs
    shown_units = shown.encode("utf-16-le", "surrogatepass")
    if not limit - 1 <= len(shown_units) // 2 <= limit:
        # Not cut, so what differs is real, also at the very end (the "selected"
        # marker, a reaction, a transcription): a shorter row is reported whole
        # by both controls, a longer one by the list box. Only a list box row of
        # just this length that grows at its end is still taken for a cut one.
        return False
    keep = min(len(shown_units), len(wanted_units)) - 2
    return keep > 0 and wanted_units[:keep] == shown_units[:keep]


_EVENT_OBJECT_FOCUS = 0x8005
_OBJID_CLIENT = -4


def announce_row_focus(lst, index: int, notify=None) -> bool:
    """Tell the screen reader that row *index* of *lst* has the focus.

    Rows inserted above the focused one shift the native focus down with it,
    so a following ``Focus(index)`` changes nothing and Windows raises no
    focus event: NVDA keeps the object of the old row (issue 1093). This
    raises ``EVENT_OBJECT_FOCUS`` for the row by hand (MSAA child id =
    index + 1). Returns whether the event was sent; off Windows, or for a
    list without a native handle, it does nothing.
    """
    if notify is None:
        try:
            import ctypes
            notify = ctypes.windll.user32.NotifyWinEvent
        except (AttributeError, ImportError, OSError):
            return False
    try:
        hwnd = lst.GetHandle()
    except Exception:
        return False
    if not hwnd or index < 0:
        return False
    try:
        notify(_EVENT_OBJECT_FOCUS, hwnd, _OBJID_CLIENT, index + 1)
    except Exception:
        logging.debug("[announce_row_focus] NotifyWinEvent failed", exc_info=True)
        return False
    return True


class MessageRowsMixin:
    """Per-row writes to the messages list."""

    def _message_row_key(self, msg):
        """The identity a row keeps across refreshes: the message id, or a
        fixed key for the two sentinel rows. A message without an id (a send
        still pending) falls back to the record object itself, which is stable
        for as long as the record is the same dict."""
        if isinstance(msg, dict):
            kind = msg.get("_type")
            if kind == "unread_separator":
                return ("separator",)
            if kind == "empty_placeholder":
                return ("placeholder",)
            mid = (msg.get("key") or {}).get("id", "")
            if mid:
                return ("id", mid)
        return ("object", id(msg))

    def _sync_message_rows(self, old_rows: list, new_rows: list, *, switching_chat=False,
                           older_page=False, quiet=False) -> None:
        """Make ``messages_list`` show *new_rows*, given that it now shows
        *old_rows*, touching only the rows that differ.

        ``self._sorted_messages`` must already be *new_rows*: rendering a row
        (the unread separator's position, the ", N de M" suffix) reads it.

        *older_page* says that *new_rows* is *old_rows* with a page of older
        messages above and nothing else changed, so a row that depends only on
        its own message is not rendered again. Only the caller knows: a refresh
        that finds new rows at the top may also carry an edited or starred
        message below them, and the diff of ids looks the same.

        *quiet* inserts without raising an event for the row the user is on;
        the caller raises one when it is done (prepend_steps.py).

        On Windows a different chat has no native row identity to preserve.
        The fallback for a refresh is a control that does not match *old_rows* — a count
        that disagrees means a targeted delete or insert would land on the
        wrong row, so the control is resynced from scratch. That is a repair of
        an inconsistency, not a way to refresh, and it is logged.
        """
        # Rendering a reply finds its quoted message by id: one map for the
        # whole pass instead of a scan of every row per reply.
        self._row_id_index = build_id_index(new_rows)
        # Also here: an export or a search names people from another thread and
        # may have built this one from the rows of an earlier pass.
        self._row_push_index = None
        try:
            _write_message_rows(self, old_rows, new_rows, switching_chat, older_page, quiet)
        finally:
            self._row_id_index = None
            self._row_push_index = None


def _position_suffix_state(panel):
    """True or False whether a row's text carries its position in the list
    (", 12 of 900"); None when the panel cannot say."""
    try:
        ui = panel.main_window.settings.get("user_interface", {})
        return bool(ui.get("show_listbox_item_count", False)
                    and getattr(panel, "_message_list_mode", "classic") == "listbox")
    except Exception:
        return None


def _render_mode(panel):
    """What the text of a row depends on besides the message: the suffix, the
    reading profile and the order saved over it, the optional pauses and the
    link preview options. Rows recorded under another mode are not reused."""
    try:
        from ui.conversation_panel.row_order import saved_order
        from ui.conversation_panel.row_reading import reading_profile
        profile = (reading_profile(panel.main_window.settings),
                   tuple(saved_order(panel.main_window.settings) or ()))
        previews = reading_options(panel.main_window.settings)
    except Exception:
        profile = previews = None
    pauses = row_pauses(getattr(getattr(panel, "main_window", None), "settings", None))
    return (_position_suffix_state(panel), profile, pauses, previews)


def _today():
    return datetime.date.today()


def _render_rows(panel, rows: list, skip=frozenset()) -> list:
    """The text of every row of *rows* that is not in *skip* (``None`` for a
    skipped one).

    It also records what each rendered row read besides its own message, in
    ``panel._independent_row_keys`` (row key -> RowReads: the ids of the
    messages it looked up, whether it read the row above, and the position
    clause its text carries). A row that read the list as a whole or the state
    of the moment (a selection, an upload, a name searched for in the rows) is
    not recorded, so it is always rendered again."""
    independent = getattr(panel, "_independent_row_keys", None)
    if independent is None:
        independent = panel._independent_row_keys = {}
    # A row's time reads "14:32" today and "yesterday 14:32" the day after:
    # what was rendered before midnight is no longer a function of the message.
    today = _today()
    mode = _render_mode(panel)
    if getattr(panel, "_independent_day", today) != today or \
            getattr(panel, "_independent_mode", mode) != mode:
        independent.clear()
    panel._independent_day = today
    panel._independent_mode = mode
    total = len(rows)
    texts = []
    for i, m in enumerate(rows):
        if i in skip:
            texts.append(None)
            continue
        panel._render_read_the_list = False
        panel._render_read_previous = False
        panel._render_position_clause = ""
        panel._render_lookups = set()
        text = panel._render_message_line(m, index=i, total=total)
        texts.append(text)
        key = panel._message_row_key(m)
        clause = panel._render_position_clause
        if panel._render_read_the_list or key[0] != "id" or (clause and text.count(clause) != 1):
            independent.pop(key, None)
        else:
            reads = RowReads(panel._render_lookups)
            reads.previous = panel._render_read_previous
            if clause:
                reads.clause = clause
            independent[key] = reads
    panel._render_read_the_list = False
    panel._render_read_previous = False
    panel._render_position_clause = ""
    panel._render_lookups = set()
    return texts


def _rows_to_reuse(panel, new_keys, n_added, total):
    """For a page of *n_added* rows put above the shown ones: which of the
    rows below do not need rendering, as ``(skip, again)``: *skip* are the
    indexes kept as they are, *again* maps an index to ``(reads, old clause, new
    clause)``: its text is the one shown, with only the position changed.

    A row is reused when it is recorded as a function of its own message, no
    message it looked up is among the new rows, and, if it read the row above,
    that row is the same (only the old first row's is not). A row whose text
    carries its position gets that part rewritten."""
    independent = getattr(panel, "_independent_row_keys", {})
    added_ids = {k[1] for k in new_keys[:n_added] if k[0] == "id"}
    state = _position_suffix_state(panel)
    if state is None:
        return frozenset(), {}
    if getattr(panel, "_independent_mode", None) != _render_mode(panel):
        return frozenset(), {}
    of = panel.main_window.i18n.t("of") if state else ""
    skip, again = set(), {}
    for i in range(n_added, total):
        reads = independent.get(new_keys[i])
        if reads is None or (reads & added_ids):
            continue
        if getattr(reads, "previous", False) and i == n_added:
            continue
        clause = getattr(reads, "clause", "")
        if clause:
            if not state:
                continue
            again[i] = (reads, clause, f"{i + 1} {of} {total}")
            continue
        if state:
            continue        # recorded without a position, so not under this mode
        skip.add(i)
    return frozenset(skip), again


def _write_message_rows(self, old_rows: list, new_rows: list, switching_chat,
                        older_page=False, quiet=False) -> None:
    """The writes of _sync_message_rows(), with the id map already built."""
    lst = self.messages_list
    started = time.monotonic()
    # Index and total are handed over: left to itself, _render_message_line()
    # finds a row's position with _sorted_messages.index(msg), a linear scan
    # per row — quadratic over the window. In an 11,000-row chat that was
    # tens of seconds on the main thread (issue #812).
    total = len(new_rows)
    # The typing row, when showing, is one row past old_rows and stays
    # there: every delete/insert index below is within the message rows.
    control_rows = message_row_count(self)
    # Preserve the typing row until sync_typing_row runs after refocusing.
    # A same-chat refresh must never take this path, even if all IDs changed.
    if switching_chat and sys.platform == "win32" and not typing_row_shown(self):
        self._independent_row_keys = {}
        texts = _render_rows(self, new_rows)
        rendered = time.monotonic()
        # Measured: 1000 rows into a list box, 92 ms with redraws and 17 ms
        # frozen. The classic list, 3000 rows: 302 ms frozen against 821 ms.
        can_freeze = hasattr(lst, "Freeze")
        if can_freeze:
            lst.Freeze()
        try:
            if self._message_list_mode == "listbox":
                lst.SetItems(texts)
            else:
                lst.DeleteAllItems()
                for index, text in enumerate(texts):
                    lst.InsertItem(index, text)
        finally:
            if can_freeze:
                lst.Thaw()
        logging.info(
            "[_sync_message_rows] switched chats (%d to %d rows). render=%dms apply=%dms",
            len(old_rows), total, (rendered - started) * 1000,
            (time.monotonic() - rendered) * 1000)
        return

    if control_rows != len(old_rows):
        logging.warning(
            "[_sync_message_rows] list out of step (control=%d, backing=%d) "
            "— resyncing from scratch", control_rows, len(old_rows))
        typing_text = self._typing_row_text if typing_row_shown(self) else ""
        self._independent_row_keys = {}
        texts = _render_rows(self, new_rows)
        lst.DeleteAllItems()
        for text in texts:
            lst.Append((text,))
        if typing_text:
            lst.Append((typing_text,))
        return

    new_keys = [self._message_row_key(m) for m in new_rows]
    deletes, inserts = plan_row_diff([self._message_row_key(m) for m in old_rows], new_keys)
    # A page of older messages added above what is shown (the caller says so,
    # see _sync_message_rows()) changes nothing of
    # the rows below it that only depend on their own message: they are not
    # rendered again. That was the cost that grew with every page, 4500 rows
    # rendered to add 900. A row that read other rows (a reply, the concise
    # profile) or the position in the list is still rendered.
    skip, again = frozenset(), {}
    if getattr(self, "_independent_day", _today()) != _today():
        self._independent_row_keys = {}
    if older_page and inserts and not deletes and inserts == list(range(len(inserts))):
        skip, again = _rows_to_reuse(self, new_keys, len(inserts), total)
    texts = _render_rows(self, new_rows, skip | again.keys())
    rendered = time.monotonic()
    if len(getattr(self, "_independent_row_keys", ())) > total + 1000:
        keep = set(new_keys)
        self._independent_row_keys = {k: v for k, v in self._independent_row_keys.items() if k in keep}
    # No redraw while the rows move, and a block goes in as one call
    # where the control takes one (the list box: its per-row selection
    # and focus restore raised an event per row for the screen reader).
    frozen = bool(deletes or inserts) and hasattr(lst, "Freeze")
    if frozen:
        lst.Freeze()
    try:
        write_rows_deleted(lst, deletes)
        insert_rows = getattr(lst, "insert_rows", None)
        for first, count in consecutive_runs(inserts):
            if insert_rows is not None:
                insert_rows(first, texts[first:first + count], quiet=quiet)
            else:
                for index in range(first, first + count):
                    lst.InsertItem(index, texts[index])
        inserted = set(inserts)
        rewritten = 0
        if len(skip) + len(inserted) < total:  # rows that may differ from what is shown
            get_row_texts = getattr(lst, "get_row_texts", None)
            shown_texts = get_row_texts() if get_row_texts is not None else None
            changes = []
            for index, text in enumerate(texts):
                if index in inserted or (text is None and index not in again):
                    continue
                shown = shown_texts[index] if shown_texts is not None else lst.GetItemText(index)
                if index in again:
                    # Made from the text shown, not from the one recorded: a
                    # reaction, an edit or a tick written in place since then
                    # is in the shown one only.
                    reads, old_clause, new_clause = again[index]
                    if shown.count(old_clause) == 1:
                        text = shown.replace(old_clause, new_clause, 1)
                        reads.clause = new_clause
                    else:
                        text = self._render_message_line(new_rows[index], index=index, total=total)
                        self._independent_row_keys.pop(new_keys[index], None)
                if not row_text_unchanged(shown, text):
                    changes.append((index, text))
            replace_rows = getattr(lst, "replace_rows", None)
            if replace_rows is not None and shown_texts is not None \
                    and len(changes) >= getattr(lst, "BULK_REPLACE_ROWS", 200):
                # Every row's position changed (a page was added above):
                # one write and one reset for the screen reader, not a
                # delete and an insert per row.
                strings = list(shown_texts)
                for index, text in changes:
                    strings[index] = text
                replace_rows(strings)
            else:
                for index, text in changes:
                    lst.SetItemText(index, text)
            rewritten = len(changes)
    finally:
        if frozen:
            lst.Thaw()
    # A pass that changed nothing is logged too when rendering alone was slow:
    # that is the worst case of issue #812 and would otherwise leave no trace.
    if deletes or inserts or rewritten or rendered - started > 0.5:
        done = time.monotonic()
        logging.info(
            "[_sync_message_rows] %d row(s) deleted, %d inserted, %d rewritten, "
            "%d row(s) total (was %d), %d not rendered again — no rebuild. render=%dms apply=%dms",
            len(deletes), len(inserts), rewritten, len(new_rows), len(old_rows), len(skip),
            (rendered - started) * 1000, (done - rendered) * 1000)
