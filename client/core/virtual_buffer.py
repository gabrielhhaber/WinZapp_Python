"""Virtual buffer: the pure model behind the system-wide keys (issue #1037).

A *buffer* is a list the user walks with global hotkeys while WinZapp stays
in the background: Accounts (shown only with two or more accounts using
the buffer, see ``virtual_buffer_accounts.py``) and Messages (the open chat).
``visible_order()`` drops a buffer its caller does not offer as available.

The chat list is not a buffer: Previous / Next chat walk it from anywhere,
say the chat's row, and the Messages buffer opens that chat (marking it read)
only when a key first acts on its messages (``opens_chosen_chat()``), so
skimming past a chat never sends it a read receipt.

Nothing here knows about wx. The window side (``main_window/virtual_buffer.py``)
reads the GUI lists, asks this module where the cursor goes and what to say,
and moves the GUI there: the list's own focused row *is* the cursor, so a
buffer and its list can never disagree.
"""

from bisect import bisect_left, bisect_right

BUFFER_IDS = ("accounts", "messages")
DEFAULT_ORDER = BUFFER_IDS

# The actions a system-wide key can be bound to, in the order Settings lists them.
ACTIONS = (
    "previous_buffer",
    "next_buffer",
    "previous_chat",
    "next_chat",
    "previous_item",
    "next_item",
    "first_item",
    "last_item",
    "move_earlier",
    "move_later",
    "move_to_1",
    "move_to_2",
    # The Messages buffer's chat: the quick composer and the recording panel.
    "send_message",
    "reply",
    "open_link",
    "start_recording",
    "pause_recording",
    "play_preview",
    "discard_recording",
    "send_voice",
    # Which incoming messages are spoken in the background.
    "cycle_speech_mode",
)
ITEM_ACTIONS = frozenset({"previous_item", "next_item", "first_item", "last_item"})
MOVE_ACTIONS = frozenset({"move_earlier", "move_later", "move_to_1", "move_to_2"})
# Previous / Next chat step the chat list as Previous / Next item step a buffer.
CHAT_ACTIONS = {"previous_chat": "previous_item", "next_chat": "next_item"}
COMPOSE_ACTIONS = frozenset({"send_message", "reply"})
VOICE_ACTIONS = frozenset({
    "start_recording", "pause_recording", "play_preview", "discard_recording", "send_voice"})


def hotkey_setting_key(action: str) -> str:
    """The ``settings["general"]`` key holding *action*'s ``{"vk", "mod"}``."""
    return f"virtual_buffer_{action}_hotkey"


HOTKEY_SETTING_KEYS = tuple(hotkey_setting_key(a) for a in ACTIONS)


def normalize_order(saved) -> list:
    """Every buffer id exactly once: *saved*'s known ids in their order, then
    the missing ones in default order. Anything malformed falls back to the
    default."""
    order = []
    if isinstance(saved, (list, tuple)):
        for buffer_id in saved:
            if buffer_id in BUFFER_IDS and buffer_id not in order:
                order.append(buffer_id)
    order.extend(b for b in DEFAULT_ORDER if b not in order)
    return order


def visible_order(saved, available) -> list:
    """The buffers the user can switch to, in their saved order."""
    return [b for b in normalize_order(saved) if b in available]


def switch_buffer(visible, active, delta: int):
    """The buffer *delta* steps from *active*, wrapping. A missing *active*
    lands on the first buffer; None when nothing is visible."""
    if not visible:
        return None
    if active not in visible:
        return visible[0]
    return visible[(visible.index(active) + delta) % len(visible)]


def current_row(item_rows, focused_row):
    """The row the cursor is on, as an item: *focused_row* itself when it is an
    item, else the first item below it (an unread separator sits right above
    the messages it introduces), else the last item. None when empty.

    *item_rows* are the list rows that are items, ascending; rows between
    them (separators, placeholders, a typing row) are skipped."""
    if not item_rows:
        return None
    i = bisect_left(item_rows, focused_row)
    if i < len(item_rows):
        return item_rows[i]
    return item_rows[-1]


def step_row(item_rows, focused_row, action: str):
    """Where an item key moves the cursor: ``(row, edge)``.

    *edge* is ``"top"`` / ``"bottom"`` when Previous / Next could not move,
    ``"empty"`` (row None) when there are no items, else None. Next and
    Previous step relative to *focused_row* even when it is not an item, so
    from an unread separator Next reads the first unread message and Previous
    the message above it."""
    if not item_rows:
        return None, "empty"
    # Already there, the key says so as the arrows do at the ends.
    if action == "first_item":
        return item_rows[0], "top" if focused_row == item_rows[0] else None
    if action == "last_item":
        return item_rows[-1], "bottom" if focused_row == item_rows[-1] else None
    if action == "next_item":
        i = bisect_right(item_rows, focused_row)
        if i < len(item_rows):
            return item_rows[i], None
        return current_row(item_rows, focused_row), "bottom"
    if action == "previous_item":
        i = bisect_left(item_rows, focused_row)
        if i > 0:
            return item_rows[i - 1], None
        return item_rows[0], "top"
    raise ValueError(f"not an item action: {action!r}")


def move_target(position: int, total: int, action: str) -> int:
    """The 0-based position *action* sends the buffer at *position* to.
    "Move to position 2" with only one buffer stays first."""
    if action == "move_earlier":
        return max(position - 1, 0)
    if action == "move_later":
        return min(position + 1, total - 1)
    if action in ("move_to_1", "move_to_2"):
        return min(int(action[-1]) - 1, total - 1)
    raise ValueError(f"not a move action: {action!r}")


def move_buffer(saved, visible, active, action: str):
    """Reorder *active* among the *visible* buffers.

    Returns ``(new_order, result)``. *new_order* is the full saved order (hidden
    buffers keep their own slots; only the visible ones are reshuffled among
    the slots they occupy). *result* is one of ``("moved", position, total)``,
    ``("already_first",)``, ``("already_last",)`` or ``("already_at",
    position, total)``, positions 1-based."""
    order = normalize_order(saved)
    visible = list(visible)
    if active not in visible:
        return order, None
    total = len(visible)
    position = visible.index(active)
    target = move_target(position, total, action)
    if target == position:
        if position == 0:
            return order, ("already_first",)
        if position == total - 1:
            return order, ("already_last",)
        return order, ("already_at", position + 1, total)
    visible.remove(active)
    visible.insert(target, active)
    shown = set(visible)
    slots = [i for i, b in enumerate(order) if b in shown]
    for slot, buffer_id in zip(slots, visible):
        order[slot] = buffer_id
    return order, ("moved", target + 1, total)


# ── Announcements ────────────────────────────────────────────────────────────

BUFFER_NAME_KEYS = {
    "accounts": "virtual_buffer_accounts",
    # Not a buffer: named only to say an empty chat list ("Chats, 0 items").
    "chats": "virtual_buffer_chats",
    "messages": "virtual_buffer_messages",
}


def join_speech(*parts) -> str:
    """One announcement from its non-empty parts."""
    return ". ".join(p for p in parts if p)


def buffer_name(buffer_id: str, translate) -> str:
    return translate(BUFFER_NAME_KEYS[buffer_id])


def buffer_summary(buffer_id: str, count: int, translate) -> str:
    """"Messages, 12 items" — said on every buffer switch."""
    name = buffer_name(buffer_id, translate)
    if count == 1:
        return translate("virtual_buffer_count_one").format(buffer=name)
    return translate("virtual_buffer_count_many").format(buffer=name, count=count)


def switch_announcement(buffer_id: str, count: int, item_text: str, translate) -> str:
    return join_speech(buffer_summary(buffer_id, count, translate), item_text)


def item_announcement(edge, item_text: str, translate, *, quiet: bool = False) -> str:
    """What an item key says. *quiet* (the user is already in the mirrored
    list, so the screen reader reads the row itself) keeps only the edge word."""
    edge_word = {"top": "virtual_buffer_top", "bottom": "virtual_buffer_bottom"}.get(edge)
    edge_text = translate(edge_word) if edge_word else ""
    if quiet:
        return edge_text
    return join_speech(edge_text, item_text)


def move_announcement(buffer_id: str, result, translate) -> str:
    """What a reorder key says: "Messages moved to position 2 of 3" and the
    "already" variants."""
    if not result:
        return ""
    name = buffer_name(buffer_id, translate)
    kind = result[0]
    if kind == "moved":
        return translate("virtual_buffer_moved").format(
            buffer=name, position=result[1], total=result[2])
    if kind == "already_first":
        return translate("virtual_buffer_already_first").format(buffer=name)
    if kind == "already_last":
        return translate("virtual_buffer_already_last").format(buffer=name)
    return translate("virtual_buffer_already_at").format(
        buffer=name, position=result[1], total=result[2])


def opens_chosen_chat(action: str, active: str) -> bool:
    """Whether *action* first opens the chat Previous / Next chat chose: a key
    acting on the Messages buffer's chat (its items, sending, starting a
    recording, a link), never a key walking Accounts. Landing on Messages from Accounts
    opens it too (the window's ``_virtual_buffer_enter``)."""
    if action in ITEM_ACTIONS:
        return active == "messages"
    return action in COMPOSE_ACTIONS or action in ("start_recording", "open_link")


def older_history_step(loading: bool, reached_start: bool, offset: int) -> str:
    """What Previous item does on the first loaded message of the open chat.

    ``"load"`` asks for older messages (the history window held in memory
    first, then the database, then the server, as Home in the list does),
    ``"loading"`` says a request is already on its way, and ``"top"`` says
    the real beginning of the conversation is reached."""
    if loading:
        return "loading"
    if reached_start and offset <= 0:
        return "top"
    return "load"
