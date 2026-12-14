"""What the starred messages windows do with a row's file, audio and keys.

The Alt+0 window and the Starred tab of the chat data list messages of any
chat, so a row is acted on in one of three ways, decided here without wx:

* **direct**: reading or saving the message's own file (play, open, save as,
  copy). The message list's handlers for these take the message itself and
  never look at the open conversation, so they run for any chat.
* **in place**: the chat of the row is the open conversation, so the message
  list's own menu and shortcuts run on it, as in the pinned messages window
  (core/pinned_list.py).
* **leave**: the chat of the row is not the open one, and the command needs
  the conversation (reply, forward, react, delete...). The window closes, the
  conversation opens on the message and the command runs there.

Tested in test_starred_actions.py.
"""

from core.pinned_list import SHOW_FOLDER, command_of, key_action

#: Ctrl+Enter by default (the catalog's ``starred`` scope): play the voice
#: message, or open the photo, video or document, where Enter goes to the
#: message in its conversation.
ACTIVATE = "starred.activate"

#: the star key: every row is starred, so it takes the star off
UNSTAR = "messages.ID_CTRL_SHIFT_O"

#: the keys that read or save the message's own file, in any chat
DIRECT = {
    "messages.ID_CTRL_SHIFT_S": "save",
    "messages.ID_CTRL_SHIFT_S.1": "save",
    "messages.ID_CTRL_C": "copy",
}

#: the file actions the message list offers on a row
SAVEABLE = frozenset({"documentMessage", "imageMessage", "videoMessage", "audioMessage"})
OPENABLE = SAVEABLE | {"locationMessage", "liveLocationMessage"}


def message_type(message) -> str:
    return str((message or {}).get("messageType") or "")


def is_audio(message) -> bool:
    return message_type(message) == "audioMessage"


def can_save(message) -> bool:
    """A photo, video, audio or document: there is a file to save."""
    return message_type(message) in SAVEABLE


def can_open(message) -> bool:
    """The "Open" button: the file in the system's own app, a location in the
    map."""
    return message_type(message) in OPENABLE


def can_activate(message) -> bool:
    """Ctrl+Enter does something: play a voice message or a sticker's sound,
    show a photo or video, open a document, a link or the text."""
    return bool(message_type(message)) and not (message or {}).get("_separator")


def chat_is_open(open_jid, entry_jid, forms) -> bool:
    """The conversation on screen is the chat of the row (*forms* is every
    address of that chat: phone and @lid)."""
    if not open_jid:
        return False
    return open_jid == entry_jid or open_jid in set(forms or ())


def activation_route(message, chat_open, transcribes) -> str:
    """What Ctrl+Enter calls on the message list's code.

    ``toggle_audio`` plays or pauses a voice message; ``viewer`` opens a photo
    or video in the media viewer (a window of its own, so it stacks over this
    one); ``open`` opens a document; ``activate`` is the list's own Enter for
    anything else, and for everything when Enter transcribes (that writes into
    the message's line, which only the open conversation holds).
    """
    kind = message_type(message)
    if chat_open and transcribes:
        return "activate"
    if kind == "audioMessage":
        return "toggle_audio"
    if kind in ("imageMessage", "videoMessage"):
        return "viewer"
    if kind == "documentMessage":
        return "open"
    return "activate"


def row_key(matches, chat_open):
    """What a key does on a starred row: ``(kind, shortcut_id)`` with kind
    ``activate``, ``unstar``, ``save``, ``copy``, ``folder``, ``run`` (the
    message list's own command, in place), ``leave`` (the same command, in the
    conversation); None when the key is not one of those.

    *matches(shortcut_id)* answers with the person's own bindings. Delete is
    not here: it removes the star, in every starred window.
    """
    if matches(ACTIVATE):
        return "activate", ACTIVATE
    if matches(UNSTAR):
        return "unstar", UNSTAR
    for shortcut_id, kind in DIRECT.items():
        if matches(shortcut_id):
            return kind, shortcut_id
    action = key_action(matches)
    if action is None:
        return None
    kind, shortcut_id = action
    if kind == "select":
        return ("folder", shortcut_id) if shortcut_id == SHOW_FOLDER else None
    if kind == "ai":
        return None
    if kind == "run" and not chat_open:
        return "leave", shortcut_id
    return kind, shortcut_id


def command_for(shortcut_id) -> str:
    """The message list's command behind a catalog id (``.1`` slots too)."""
    return command_of(shortcut_id)


def gone_after_action(records, message_id) -> bool:
    """After a command ran in place, the row is gone from the list: the
    conversation no longer holds the message (the command was a delete), or
    its copy lost the star. The message was made resident before the command
    ran, so a missing one was removed by it."""
    for record in records or ():
        if str(((record or {}).get("key") or {}).get("id") or "") == str(message_id):
            return not record.get("starred", True)
    return True
