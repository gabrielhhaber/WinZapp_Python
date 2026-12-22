"""Deleting many rows of the classic message list (wx.ListCtrl) at once.

Measured on a list of 5718 rows, hidden window, no screen reader: deleting
4794 rows one by one took about 1000 ms, writing the 924 that stay into an
emptied list about 43 ms. The per-row path keeps what a screen reader needs for
a few rows (the others do not move); for thousands the content is replaced and
the focus and selection are put back once.
"""

BULK_DELETE_ROWS = 200
# GetItemText() of the list view returns at most 511 UTF-16 units (see
# message_rows.py), so a longer row cannot be read back and written again whole.
READ_BACK_LIMIT = 500


def _utf16_units(text: str) -> int:
    """The length the list view counts: an emoji outside the basic plane is two."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def delete_rows_classic(lst, rows) -> None:
    """Delete *rows* (indexes, highest first) from a wx.ListCtrl-like *lst*.

    Same result as DeleteItem() on each: the rows left, in order, and the
    focused and selected row following its message (or, if it was deleted, the
    row that took its place).
    """
    rows = list(rows)
    if len(rows) < BULK_DELETE_ROWS:
        for row in rows:
            lst.DeleteItem(row)
        return
    count = lst.GetItemCount()
    gone = {row for row in rows if 0 <= row < count}
    focused = lst.GetFocusedItem()
    kept = [lst.GetItemText(i) for i in range(count) if i not in gone]
    if any(_utf16_units(text) >= READ_BACK_LIMIT for text in kept):
        # A row this long may have come back cut: delete the rows one by one
        # instead, which leaves every kept row exactly as it is.
        for row in rows:
            lst.DeleteItem(row)
        return
    lst.DeleteAllItems()
    for index, text in enumerate(kept):
        lst.InsertItem(index, text)
    if focused is not None and focused >= 0 and kept:
        # What the control does itself: the focus follows its row; a deleted
        # focused row leaves the focus on the row that takes its place (the last
        # one if there is none), and then nothing is selected.
        target = min(focused - sum(1 for row in gone if row < focused), len(kept) - 1)
        lst.Focus(target)
        if focused not in gone:
            lst.Select(target)
        lst.EnsureVisible(target)


def write_rows_deleted(lst, rows) -> None:
    """Delete *rows* (indexes, highest first) from whichever list control is
    in use: the list box in one call, the classic list in one rebuild from
    BULK_DELETE_ROWS, and row by row otherwise (a few rows, or a stub)."""
    rows = list(rows)
    if not rows:
        return
    bulk = getattr(lst, "delete_rows", None)
    if bulk is not None:
        bulk(rows)
    elif hasattr(lst, "DeleteAllItems") and hasattr(lst, "GetFocusedItem"):
        delete_rows_classic(lst, rows)
    else:
        for row in rows:
            lst.DeleteItem(row)
