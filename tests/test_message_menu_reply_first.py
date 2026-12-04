"""Reply leads the message's own context-menu items (issue #1044)."""

import inspect

from ui.conversation_panel.message_menu import MessageMenuMixin


def _source():
    return inspect.getsource(MessageMenuMixin._message_context_menu)


def test_reply_item_is_added_before_go_to_quoted():
    src = _source()
    assert src.index("i18n.t('reply_message')") < src.index("i18n.t('goto_quoted')")


def test_reply_item_is_the_first_item_of_the_messages_own_menu():
    src = _source()
    reply = src.index("i18n.t('reply_message')")
    # Nothing but the call-return item and the bulk entries (on `root`) may
    # precede it.
    for later in ("most_used_reactions", "message_data", "copy_message_text", "react_to_message"):
        assert reply < src.index(later)
