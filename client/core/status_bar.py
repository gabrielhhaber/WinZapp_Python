"""The status bar at the bottom of the main window (issue #1162).

Pure, wx-free rules: which items exist, the order and on/off state the person
saved, how each item's value becomes a field of text, and the tracker of file
transfers. ``main_window/status_bar.py`` gathers the live values and paints the
fields; ``ui/dialogs/status_bar_options.py`` edits the saved configuration.

An item with no value to show is left out of the bar: nothing here estimates.
Adding an item means one ``Item`` row, one label key and one ``_RENDER`` entry.
"""

from core.sentence_end import close_sentence
import threading
import time
from collections import OrderedDict

SECTION = "status_bar"

#: (id, label key, shown by default). The order is the default order of the bar.
#: The last six depend on what is open and appear only then.
ITEMS = (
    ("connection", "status_bar_item_connection", True),
    ("sync", "status_bar_item_sync", True),
    ("account", "status_bar_item_account", False),
    ("chats", "status_bar_item_chats", False),
    ("unread", "status_bar_item_unread", True),
    ("pending", "status_bar_item_pending", True),
    ("failed", "status_bar_item_failed", True),
    ("transfers", "status_bar_item_transfers", True),
    ("transfer_progress", "status_bar_item_transfer_progress", True),
    ("background", "status_bar_item_background", False),
    ("chat_loaded", "status_bar_item_chat_loaded", True),
    ("chat_unread", "status_bar_item_chat_unread", True),
    ("chat_selected", "status_bar_item_chat_selected", True),
    ("participants", "status_bar_item_participants", True),
    ("search_results", "status_bar_item_search_results", True),
    ("recording", "status_bar_item_recording", True),
    ("playback", "status_bar_item_playback", True),
)

ITEM_IDS = tuple(item[0] for item in ITEMS)
_DEFAULT_ON = {item[0]: item[2] for item in ITEMS}
_LABEL_KEYS = {item[0]: item[1] for item in ITEMS}

#: A download or upload whose progress was not reported for this long is
#: treated as over: an aborted transfer never announces its end.
TRANSFER_STALE_SECONDS = 60.0


def label_key(item_id):
    return _LABEL_KEYS[item_id]


def default_items():
    """The default configuration: every item in default order, with its default state."""
    return [{"id": item_id, "on": _DEFAULT_ON[item_id]} for item_id in ITEM_IDS]


def normalize_items(saved):
    """The saved item list as a complete, valid one.

    Unknown ids and duplicates are dropped; an item the saved list does not
    know (added by a later version) goes at the end in its default state; a
    missing or unusable list is the default configuration."""
    result, seen = [], set()
    for entry in saved if isinstance(saved, list) else []:
        if not isinstance(entry, dict):
            continue
        item_id = entry.get("id")
        if item_id not in _DEFAULT_ON or item_id in seen:
            continue
        seen.add(item_id)
        on = entry.get("on")
        result.append({"id": item_id, "on": on if isinstance(on, bool) else _DEFAULT_ON[item_id]})
    for item_id in ITEM_IDS:
        if item_id not in seen:
            result.append({"id": item_id, "on": _DEFAULT_ON[item_id]})
    return result


def is_enabled(settings):
    """Whether the bar is shown at all (default: yes)."""
    section = settings.get(SECTION) if isinstance(settings, dict) else None
    value = section.get("enabled") if isinstance(section, dict) else None
    return value if isinstance(value, bool) else True


def items_of(settings):
    section = settings.get(SECTION) if isinstance(settings, dict) else None
    return normalize_items(section.get("items") if isinstance(section, dict) else None)


def moved(items, index, step):
    """*items* with the entry at *index* moved by *step*, and its new index.
    Unchanged at either end."""
    target = index + step
    if not 0 <= index < len(items) or not 0 <= target < len(items):
        return list(items), index
    result = list(items)
    result[index], result[target] = result[target], result[index]
    return result, target


def format_clock(timestamp):
    """HH:MM of a Unix time, or '' when it is not a usable time."""
    try:
        return time.strftime("%H:%M", time.localtime(float(timestamp)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def format_duration(seconds):
    """M:SS (or H:MM:SS from an hour) of a number of seconds; '' when unusable."""
    try:
        total = int(seconds)
    except (TypeError, ValueError, OverflowError):
        return ""
    if total < 0:
        return ""
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _count(values, key):
    value = values.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _render_connection(i18n, v):
    state = v.get("connection")
    key = {"online": "status_bar_connected", "offline": "status_bar_disconnected",
           "offline_mode": "status_bar_offline_mode"}.get(state)
    return i18n.t(key) if key else ""


def _render_sync(i18n, v):
    if v.get("syncing"):
        return i18n.t("status_bar_syncing")
    clock = format_clock(v.get("last_sync"))
    return i18n.t("status_bar_last_sync").format(time=clock) if clock else ""


def _render_account(i18n, v):
    name = v.get("account")
    return i18n.t("status_bar_account").format(name=name) if isinstance(name, str) and name else ""


def _counter(key, count_key):
    def render(i18n, v):
        count = _count(v, count_key)
        return i18n.t(key).format(count=count) if count is not None else ""
    return render


def _render_selected(i18n, v):
    """The messages chosen for a group action: nothing for none, its own wording
    for one, the count from two on. The count is the explicit selection, never
    the row the list control highlights under the focus."""
    count = _count(v, "chat_selected")
    if not count:
        return ""
    if count == 1:
        return i18n.t("status_bar_chat_selected_one")
    return i18n.t("status_bar_chat_selected").format(count=count)


def _render_unread(i18n, v):
    messages, chats = _count(v, "unread_messages"), _count(v, "unread_chats")
    if messages is None or chats is None:
        return ""
    return i18n.t("status_bar_unread").format(messages=messages, chats=chats)


def _render_failed(i18n, v):
    count = _count(v, "failed")
    return i18n.t("status_bar_failed").format(count=count) if count else ""


def _render_pending(i18n, v):
    count = _count(v, "pending")
    return i18n.t("status_bar_pending").format(count=count) if count else ""


def _render_transfers(i18n, v):
    uploads, downloads = _count(v, "uploads") or 0, _count(v, "downloads") or 0
    if not uploads and not downloads:
        return ""
    return i18n.t("status_bar_transfers").format(uploads=uploads, downloads=downloads)


def _render_transfer_progress(i18n, v):
    percent = _count(v, "transfer_percent")
    return i18n.t("status_bar_transfer_progress").format(percent=min(percent, 100)) \
        if percent is not None else ""


def _render_background(i18n, v):
    text = v.get("background")
    return text if isinstance(text, str) else ""


def _render_search(i18n, v):
    count = _count(v, "search_results")
    return i18n.t("status_bar_search_results").format(count=count) if count is not None else ""


def _render_recording(i18n, v):
    text = format_duration(v.get("recording_seconds")) if v.get("recording_seconds") is not None else ""
    return i18n.t("status_bar_recording").format(time=text) if text else ""


def _render_playback(i18n, v):
    playback = v.get("playback")
    if not (isinstance(playback, (tuple, list)) and len(playback) == 2):
        return ""
    elapsed, total = format_duration(playback[0]), format_duration(playback[1])
    if not elapsed or not total:
        return ""
    key = "status_bar_playback_paused" if v.get("playback_state") == "paused" else "status_bar_playback"
    return i18n.t(key).format(elapsed=elapsed, total=total)


_RENDER = {
    "connection": _render_connection,
    "sync": _render_sync,
    "account": _render_account,
    "chats": _counter("status_bar_chats", "chats"),
    "unread": _render_unread,
    "pending": _render_pending,
    "failed": _render_failed,
    "transfers": _render_transfers,
    "transfer_progress": _render_transfer_progress,
    "background": _render_background,
    "chat_loaded": _counter("status_bar_chat_loaded", "chat_loaded"),
    "chat_unread": _counter("status_bar_chat_unread", "chat_unread"),
    "chat_selected": _render_selected,
    "participants": _counter("status_bar_participants", "participants"),
    "search_results": _render_search,
    "recording": _render_recording,
    "playback": _render_playback,
}


def compose_fields(i18n, items, values):
    """The texts of the bar, in the order of *items*: only enabled items that
    have something to say, each closed with a full stop unless it already ends
    in a pause (core/sentence_end.py), so a screen reader reading the whole bar
    (NVDA+End joins the fields with a space) stops between the pieces. *values* holds what the app knows now; a key it
    does not know is simply absent, and its item is left out."""
    fields = []
    for entry in items:
        if not entry.get("on"):
            continue
        render = _RENDER.get(entry.get("id"))
        text = render(i18n, values) if render else ""
        text = close_sentence(text.strip()) if isinstance(text, str) else ""
        if text:
            fields.append(text)
    return fields


def count_failed_sends(chats) -> int:
    """Messages stored with the "failed to send" mark, over *chats* (a dict of chats)."""
    failed = 0
    for chat in list(chats.values()):
        records = (((chat.get("messages") or {}).get("messages") or {}).get("records") or []
                   if isinstance(chat, dict) else [])
        failed += sum(1 for record in list(records)
                      if isinstance(record, dict) and record.get("_send_failed"))
    return failed


class TransferTracker:
    """The file transfers under way, from the progress the app is told about.

    Uploads come from the message queue (a media message being sent); a
    fraction is recorded only when the server reports a real one. Downloads
    are the ones whose progress events keep arriving, until the request itself
    ends: ``finish`` comes from the worker thread that made it, ``note`` from
    the UI thread, so one lock covers both. A progress event that was already
    queued when its download ended is ignored (``_ended``), until a new
    request for the same id begins."""

    _ENDED_KEPT = 256

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._downloads = {}   # id -> (fraction, last update)
        self._uploads = {}
        self._ended = OrderedDict()   # download ids whose request is over

    def begin(self, kind, transfer_id):
        """A request for *transfer_id* starts: late events of an older one are history."""
        if kind != "upload" and transfer_id:
            with self._lock:
                self._ended.pop(transfer_id, None)

    def note(self, kind, transfer_id, fraction):
        """Record a progress event. *kind* is 'upload' or 'download'."""
        try:
            fraction = float(fraction)
        except (TypeError, ValueError):
            return
        if fraction != fraction or not transfer_id:
            return
        fraction = max(0.0, min(1.0, fraction))
        with self._lock:
            if kind != "upload" and transfer_id in self._ended:
                return
            table = self._uploads if kind == "upload" else self._downloads
            self._live(table)       # bounded even while nothing reads the bar
            previous = table.get(transfer_id, (0.0, 0))[0]
            table[transfer_id] = (max(previous, fraction), self._clock())

    def clear(self, kind):
        """Forget every transfer of *kind*: the app knows none is running."""
        with self._lock:
            (self._uploads if kind == "upload" else self._downloads).clear()

    def finish(self, kind, transfer_id):
        with self._lock:
            if kind == "upload":
                self._uploads.pop(transfer_id, None)
                return
            self._downloads.pop(transfer_id, None)
            if transfer_id:
                self._ended[transfer_id] = True
                self._ended.move_to_end(transfer_id)
                while len(self._ended) > self._ENDED_KEPT:
                    self._ended.popitem(last=False)

    def _live(self, table):
        now = self._clock()
        for key in [k for k, (fraction, at) in table.items()
                    if fraction >= 1.0 or now - at > TRANSFER_STALE_SECONDS]:
            del table[key]
        return table

    def download_count(self):
        with self._lock:
            return len(self._live(self._downloads))

    def upload_fractions(self):
        with self._lock:
            return [fraction for fraction, _at in self._live(self._uploads).values()]

    def download_fractions(self):
        with self._lock:
            return [fraction for fraction, _at in self._live(self._downloads).values()]


def bar_rect_at_bottom(client_width: int, client_height: int, bar_height: int):
    """Where the bar belongs: the full width of the window's client area, along
    its bottom edge, as (x, y, width, height). NVDA finds the status bar by
    asking Windows for the object under the window's bottom-left corner, so a
    bar that is not there is read as whatever else is."""
    height = max(0, min(bar_height, client_height))
    return (0, max(0, client_height - height), max(0, client_width), height)


def is_misplaced(current, wanted) -> bool:
    """Whether the bar's rectangle differs from *wanted* (both x, y, w, h)."""
    return tuple(current) != tuple(wanted)
