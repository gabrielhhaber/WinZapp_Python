"""Disable Windows-only self-updater menu entries and handlers on Linux.

Linux installs (Flatpak, distro packages, tarballs) are updated through their
package manager or by downloading a newer release; upstream's batch/ZIP
updater targets Windows executables only. Items are hidden while not
refreshing the menu bar and temporarily restored during _refresh_menubar so
upstream's FindItemById(...).SetItemLabel(...) calls never hit None.
"""

import logging


def _hide(frame):
    frame._linux_hidden_pos = []
    for menu, item in getattr(frame, "_linux_hidden_items", []):
        items = list(menu.GetMenuItems())
        pos = next((i for i, it in enumerate(items) if it.GetId() == item.GetId()), None)
        if pos is not None:
            menu.Remove(item)
            frame._linux_hidden_pos.append((menu, pos, item))


def _unhide(frame):
    for menu, pos, item in reversed(getattr(frame, "_linux_hidden_pos", [])):
        menu.Insert(pos, item)
    frame._linux_hidden_pos = []


def _collect_hidden_items(frame):
    mb = frame.GetMenuBar()
    if mb is None:
        return
    frame._linux_hidden_items = []
    for attr in ("_ID_FORCE_UPDATE", "_ID_FORCE_REINSTALL_ZIP", "_ID_FORCE_REINSTALL_WPP"):
        item_id = getattr(frame, attr, None)
        if item_id is not None:
            item, menu = mb.FindItem(int(item_id))
            if item is not None:
                frame._linux_hidden_items.append((menu, item))
    _hide(frame)


def install():
    from main_window import window_chrome, updates

    orig_build = window_chrome.WindowChromeMixin._build_menubar

    def build(self, *args, **kwargs):
        result = orig_build(self, *args, **kwargs)
        try:
            _collect_hidden_items(self)
        except Exception:
            logging.exception("[menubar_linux] could not hide Windows updater menu items")
        return result

    window_chrome.WindowChromeMixin._build_menubar = build

    orig_refresh = window_chrome.WindowChromeMixin._refresh_menubar

    def refresh(self, *args, **kwargs):
        _unhide(self)
        try:
            return orig_refresh(self, *args, **kwargs)
        finally:
            _hide(self)

    window_chrome.WindowChromeMixin._refresh_menubar = refresh

    def no_updater(self, *args, **kwargs):
        logging.info("[menubar_linux] Windows self-updater is disabled on Linux")

    updates.UpdatesMixin._start_update_checker = no_updater
    updates.UpdatesMixin._on_force_update = no_updater
    updates.UpdatesMixin._on_force_reinstall_zip = no_updater
    updates.UpdatesMixin._start_wpp_update_checker = no_updater
    updates.UpdatesMixin._on_force_reinstall_wpp = no_updater
