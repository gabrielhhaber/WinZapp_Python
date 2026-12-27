"""Deleting many rows of the message list at once, for either list control.

The list box takes them in one call (``delete_rows``). The classic list
(wx.ListCtrl) is written row by row, even for thousands of rows: emptying it
and writing back the rows that stay is about twenty times faster (5718 rows,
4794 deleted: about 43 against 1000 ms), but its focus has to be put back on
the row the user is on, which reads that row again, and on the way the focus
events can reach the first row and load another page into a list half written
(docs/traps/screen-reader-speech.md, "The message list is never cleared on
refresh").
"""


def write_rows_deleted(lst, rows) -> None:
    """Delete *rows* (indexes, highest first) from *lst*."""
    rows = list(rows)
    if not rows:
        return
    bulk = getattr(lst, "delete_rows", None)
    if bulk is not None:
        bulk(rows)
    else:
        for row in rows:
            lst.DeleteItem(row)
