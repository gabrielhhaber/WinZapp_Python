"""VirtualBufferLinksMixin — part of MainWindow (see main_window/__init__.py).

The virtual buffer's Open link key (issue #1037): the links of the message
under the Messages buffer's cursor, found and opened exactly as in the window
(``ui/conversation_panel/links.py``): its own links, never the quoted
message's; a WhatsApp group invitation or call link is answered in WinZapp,
any other goes to the default browser.

No link is said; one opens at once; two or more open a small list
(``ui/dialogs/link_chooser.py``) where Enter opens the selected one and
Escape gives the focus back to the program that had it.
"""

from core.call_links import parse_call_link
from core.dialog_foreground import force_foreground
from core.group_invitation_link import invitation_code


def _link_chooser(links, i18n, before_cancel):
    from ui.dialogs.link_chooser import LinkChooserDialog
    return LinkChooserDialog(links, i18n, before_cancel)


class VirtualBufferLinksMixin:
    # The dialog's maker, a seam for tests (none may open a window).
    _link_chooser_factory = staticmethod(_link_chooser)

    def _virtual_buffer_open_link(self):
        if self._virtual_buffer_dialog_forward():
            return
        panel = self.conversations_panel
        if panel._no_conversation_open_announced():
            return
        _rows, row = self._virtual_buffer_cursor("messages")
        messages = panel._sorted_messages
        msg = messages[row] if row is not None and row < len(messages) else None
        links = panel._message_own_links(msg) if isinstance(msg, dict) else []
        if not links:
            self._virtual_buffer_speak(self.i18n.t("virtual_buffer_no_links"))
            return
        if len(links) == 1:
            self._virtual_buffer_open_url(links[0])
            return
        url, previous = self._virtual_buffer_show_dialog(
            lambda give_back: self._link_chooser_factory(links, self.i18n, give_back),
            lambda d: d.url())
        if url:
            self._virtual_buffer_open_url(url)
        elif previous:
            # Escape: back to the program in use. An opened link keeps the
            # focus it takes (the browser, WinZapp's join dialog).
            force_foreground(previous)

    def _virtual_buffer_open_url(self, url: str):
        # Said first: a group invitation or a call link opens a WinZapp
        # dialog, and the answer would wait behind it.
        self._virtual_buffer_speak(self.i18n.t("virtual_buffer_opening_link"))
        if invitation_code(url) or parse_call_link(url)[1]:
            # That dialog belongs to the main window: bring it to the front,
            # or it opens behind the program in use, unheard.
            self.restore_window()
        self.conversations_panel._activate_link(url)
