"""The parts of the WhatsApp-style layout that are drawn, not native text.

Map of the package:

* colours.py         the colours, no wx
* row_data.py        what a row of each list says, no wx
* message_content.py what a bubble shows, no wx
* bubble_layout.py   wrapping, sizes and scrolling, no wx
* avatars.py         profile pictures: asked for, kept, forgotten
* drawing.py         fonts and shapes
* rows.py            the lists and the icon rail, painted by the native lists
* messages.py        the message bubbles, over the native list
* pointer_reading.py the text under the mouse, for the screen reader
* chat_header.py     the open chat's name bar

ui/whatsapp_layout.py calls install() each time the layout, the colours, the
font size or the language change.
"""

from __future__ import annotations

import logging


def _side_lists(main_window):
    """[(name, list, rows)] of the lists drawn as two-line rows."""
    from ui.wa_views.row_data import CallRows, ChatRows, StatusRows
    found = []
    for name in ("conversations_panel", "archived_conversations_panel", "locked_conversations_panel"):
        panel = getattr(main_window, name, None)
        lst = getattr(panel, "conversations_list", None)
        if lst is not None:
            found.append((name, lst, ChatRows(
                main_window, panel, locked=name.startswith("locked"), typing=name == "conversations_panel")))
    calls = getattr(main_window, "calls_panel", None)
    for tab, lst in (getattr(calls, "_lists", None) or {}).items():
        found.append((f"calls:{tab}", lst, CallRows(calls, tab)))
    status = getattr(main_window, "status_panel", None)
    lst = getattr(status, "_status_list", None)
    if lst is not None:
        found.append(("status", lst, StatusRows(status)))
    return found


def install(main_window) -> None:
    """Draw the lists; again on a later call, bring them up to date. A part
    that cannot be drawn is logged and stays the native control it is."""
    from ui.wa_views.avatars import AvatarStore
    from ui.wa_views.chat_header import ChatHeader
    from ui.wa_views.messages import MessageView
    from ui.wa_views.rows import NavPainter, RowsPainter
    if getattr(main_window, "_wa_avatars", None) is None:
        main_window._wa_avatars = AvatarStore(main_window)
    views = getattr(main_window, "_wa_views", None)
    if views is None:
        views = main_window._wa_views = {}

    makers = {}
    nav = getattr(main_window, "navigation_panel", None)
    if nav is not None:
        makers["nav"] = lambda: NavPainter(nav)
    for name, lst, rows in _side_lists(main_window):
        makers[name] = lambda lst=lst, rows=rows: RowsPainter(lst, main_window, rows)
    panel = getattr(main_window, "conversations_panel", None)
    for mode, lst in (getattr(panel, "_message_list_controls", None) or {}).items():
        makers[f"messages:{mode}"] = lambda lst=lst: MessageView(panel, lst)
    header = getattr(panel, "_conv_data_btn", None)
    if header is not None:
        makers["header"] = lambda: ChatHeader(panel, header)
    for name, make in makers.items():
        try:
            if name in views:
                if views[name] is not None:
                    views[name].apply()
            else:
                views[name] = None      # one try each
                views[name] = make()
        except Exception:
            logging.exception("[wa_views] %s is not drawn", name)
