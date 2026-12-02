"""Pop-up menus that leave nothing bound on their window.

A context menu is built per use: ``menu.Append(wx.ID_ANY, ...)`` for each item
and ``self.Bind(wx.EVT_MENU, handler, item)`` on the window that pops it up.
Nothing unbinds the handler when the menu is destroyed, so every time a menu
opens the window gains one dynamic handler per item, for the life of the
process. wxWidgets scans a window's whole dynamic handler list for every event
that reaches it, so a conversation panel that has opened a few thousand menus
is slower on *every* event, and a stale entry can even fire for an id a later
menu reuses (issue #992: a delay that grows with the hours the program has
been open, only in the conversation panel, gone after a restart).

``releases_menu_binds`` marks a method that builds and pops up a menu. Every
``EVT_MENU`` handler it binds on ``self`` is unbound when the method returns,
that is after ``PopupMenu()``, which dispatches the chosen command before it
returns.
"""

import functools
import logging

import wx


def releases_menu_binds(method):
    """Unbind the ``EVT_MENU`` handlers *method* binds on ``self``."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        if "Bind" in getattr(self, "__dict__", {}):
            # Already inside another releasing method of the same window: the
            # outer one unbinds everything.
            return method(self, *args, **kwargs)
        bind = getattr(self, "Bind", None)
        if bind is None:
            # A plain stub standing in for the window (tests): nothing to undo.
            return method(self, *args, **kwargs)
        recorded = []

        def recording_bind(event, handler, *args, **kwargs):
            # Forwarded exactly as given: a stub's Bind may take fewer arguments.
            bind(event, handler, *args, **kwargs)
            if event is wx.EVT_MENU:
                source = args[0] if args else kwargs.get("source")
                item_id = args[1] if len(args) > 1 else kwargs.get("id", wx.ID_ANY)
                id2 = args[2] if len(args) > 2 else kwargs.get("id2", wx.ID_ANY)
                # The item's id is read now: by the time the handlers are
                # unbound the menu is destroyed and the item cannot be asked.
                recorded.append((event, handler,
                                 source.GetId() if source is not None else item_id, id2))

        self.Bind = recording_bind
        try:
            return method(self, *args, **kwargs)
        finally:
            del self.Bind
            for event, handler, item_id, id2 in recorded:
                try:
                    self.Unbind(event, source=None, id=item_id, id2=id2, handler=handler)
                except Exception:
                    logging.warning("[menu_binds] could not unbind a menu handler", exc_info=True)

    return wrapper
