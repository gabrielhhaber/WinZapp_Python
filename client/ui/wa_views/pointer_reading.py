"""What a screen reader reads under the mouse over the drawn bubbles.

The bubbles are one window over the whole conversation, and a screen reader
that follows the mouse only speaks when the object under it changes: a name
changed on that one window was never heard. So each row of the list is given to
it as an object of its own (MSAA hit testing), with the text of the native row,
read at the moment it is asked for.

The signatures are the ones wxPython calls: what C++ takes by pointer comes back
in the returned tuple.
"""

from __future__ import annotations

import wx


class BubblesAccessible(wx.Accessible):
    """Child *n* of the view is row n - 1 of the list it covers."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view

    def _row(self, child_id) -> int:
        index = child_id - 1
        return index if 0 <= index < self.view.lst.GetItemCount() else -1

    def HitTest(self, pt):
        point = self.view.ScreenToClient(pt)
        width, height = self.view.GetClientSize()
        if not (0 <= point.x < width and 0 <= point.y < height):
            return wx.ACC_FALSE, 0, None
        index = self.view.hit(point.y)
        child = index + 1 if self._row(index + 1) >= 0 else 0
        # Only the object itself means "the list"; 0 with none means nothing.
        return wx.ACC_OK, child, None if child else self

    def GetChildCount(self):
        return wx.ACC_OK, self.view.lst.GetItemCount()

    def GetChild(self, childId):
        # The rows are simple elements, with no object of their own.
        return wx.ACC_OK, None

    def GetName(self, childId):
        if childId == 0:
            return wx.ACC_OK, self.view.list_name()
        index = self._row(childId)
        return wx.ACC_OK, self.view.lst.GetItemText(index) if index >= 0 else ""

    def GetRole(self, childId):
        return wx.ACC_OK, wx.ROLE_SYSTEM_LIST if childId == 0 else wx.ROLE_SYSTEM_LISTITEM

    def GetState(self, childId):
        return wx.ACC_OK, wx.ACC_STATE_SYSTEM_READONLY

    def GetLocation(self, elementId):
        width, height = self.view.GetClientSize()
        top = 0
        if elementId:
            top, height = next(((y, tall) for index, y, tall in self.view.scroller.rows()
                                if index == elementId - 1), (0, 0))
            width = width if height else 0
        return wx.ACC_OK, wx.Rect(self.view.ClientToScreen(wx.Point(0, top)), wx.Size(width, height))
