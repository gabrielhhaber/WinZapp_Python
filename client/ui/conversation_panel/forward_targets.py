"""Who a forward goes to: the pure rules of the forward dialog's selection.

The dialog has a search box that rebuilds its rows while the marked chats stay
marked. Reading the recipients from the rows on screen dropped, without a word,
every marked chat the last search did not show: marking "Ana", searching for
"Bruno" and marking him sent the message to Bruno alone. So the recipients come
from all the chats of the dialog, and `hidden_names()` lets the dialog say which
marked ones the search is not showing: this is the window that sends, and a
recipient nobody was reminded of is the costliest surprise it can give.
"""


def dialog_rows(chats, names) -> list:
    """The dialog's (jid, name) rows, fixed when it opens: a message arriving
    meanwhile may rewrite a chat's `remoteJid` in place (an @lid linked to its
    number), and a chat marked under one address must be found under it."""
    return [(chat.get("remoteJid", ""), name) for chat, name in zip(chats, names)]


def rows_matching(rows, query) -> list:
    """The rows whose name holds *query*, or all of them without one."""
    wanted = query.strip().lower()
    return [row for row in rows if wanted in row[1].lower()]


def chosen_targets(rows, marked, focused_jid="") -> list:
    """The (jid, name) list a forward goes to, in the order of *rows* (every
    chat of the dialog, shown by the search or not). With nothing marked it is
    the focused row alone; `focused_jid` is ignored otherwise."""
    wanted = set(marked) or ({focused_jid} if focused_jid else set())
    targets = {}
    for jid, name in rows:
        if jid and jid in wanted:
            targets.setdefault(jid, name)
    return list(targets.items())


def hidden_names(rows, marked, listed_jids) -> list:
    """Names of the marked chats missing from the rows on screen."""
    left = set(marked) - set(listed_jids)
    return [name for _jid, name in chosen_targets(rows, left)] if left else []
