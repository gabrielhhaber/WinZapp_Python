"""Rows of the open conversation by message id, for one rendering pass.

Rendering a reply looks its quoted message up in the rows. Done as a scan per
reply, a pass over N rows costs N times the number of replies: with a few
thousand rows on screen that was seconds on the window thread. The pass builds
this map once instead.
"""


def build_id_index(rows) -> dict:
    """``{message id: [rows with that id, in order]}``.

    A list per id, not one row, because a caller that rejects the first match
    carries on with the next one, as the scan it replaces did.
    """
    index: dict = {}
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        message_id = (row.get("key") or {}).get("id")
        if message_id:
            index.setdefault(message_id, []).append(row)
    return index


class RowsById:
    """build_id_index() made at the first lookup.

    For a pass that writes a few rows out of thousands and runs many times (the
    steps of selection_steps.py): most rows quote nothing, and a map kept from
    one step to the next would answer with rows that changed in between."""

    def __init__(self, rows):
        self._rows, self._index = rows, None

    def get(self, message_id, default=()):
        if self._index is None:
            self._index = build_id_index(self._rows)
        return self._index.get(message_id, default)


def messages_with_id(panel, message_id) -> list:
    """The rows of *panel*'s open conversation with *message_id*, in order.

    Uses the map the running pass built (``panel._row_id_index``); outside a
    pass it scans.
    """
    index = getattr(panel, "_row_id_index", None)
    if index is None:
        # Outside a rows pass (one row rendered alone): a scan, and nothing
        # records the lookup, so no state is left behind.
        return [row for row in getattr(panel, "_sorted_messages", None) or ()
                if isinstance(row, dict) and (row.get("key") or {}).get("id") == message_id]
    note_list_read(panel, message_id)
    return index.get(message_id, ())


def note_list_read(panel, message_id=None) -> None:
    """Say that the row being rendered read the list, or the state of the
    moment (a selection, an upload in progress).

    A row that did not is a pure function of its own message and of settings
    and names that change through their own refresh. When a page of older
    messages is added above it, its text cannot change, so the pass does not
    render it again (see message_rows.py). A row that looked up one message by
    id (a reply finding the message it quotes) can only change if that message
    is among the rows added; any other read of the list makes the row render
    again every time.
    """
    if message_id:
        lookups = getattr(panel, "_render_lookups", None)
        if lookups is None:
            lookups = panel._render_lookups = set()
        lookups.add(message_id)
    else:
        panel._render_read_the_list = True


class RowReads(frozenset):
    """What a rendered row read besides its own message: the ids it looked up
    (the frozenset itself), and

    * ``previous``: it read the row above (the concise profile). Adding rows
      above the list changes it only for the old first row, whose row above is
      new;
    * ``clause``: its text carries its position (", 12 of 900"), the clause
      being that part. The rest of the text does not depend on where the row
      is, so the text shown is made again by changing the clause.
    """
    previous = False
    clause = ""


def note_previous_row_read(panel) -> None:
    """The row being rendered read the row above it, and nothing else of the list."""
    panel._render_read_previous = True


def note_position_read(panel, clause: str) -> None:
    """The row being rendered put its position in the list into its text, as *clause*."""
    panel._render_position_clause = clause
