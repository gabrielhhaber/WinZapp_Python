"""Asks the phone for the media of a history message the store holds no record
of (issue #1242).

A history sync can carry an old voice message or photo without its media key and
path. The stored message then has no media record, so there is nothing to
download and nothing to send a media retry with. WhatsApp Web's answer is the
placeholder resend: a peer request (`PLACEHOLDER_MESSAGE_RESEND`) to the
account's own phone, which sends the whole message again. whatsmeow hands it
back as an ordinary message event carrying the id of the request
(`UnavailableRequestID`); the bridge stores it like any message, with its media
record, and the download goes on.

neonize already has both halves (`build_unavailable_message_request`,
`send_peer_message`); nothing here needs a patch. The answer is waited for like
a media retry's (`media_retry.Answers`). A message that arrives this way is
already in the app, so the event handler stores it quietly (see `expected`).
Nothing here logs a JID, a name or a key.
"""
import logging

import media_retry
import msgmap

log = logging.getLogger("bridge")

#: how long to wait for the phone's copy; under the client's 60 s read timeout
TIMEOUT = 35.0


def answers_of(s):
    """The session's waiting list (created on first use)."""
    answers = getattr(s, "placeholder_answers", None)
    if answers is None:
        answers = s.placeholder_answers = media_retry.Answers()
    return answers


def expected(s, msg_id) -> bool:
    """Is `msg_id` a message this session asked the phone for?"""
    return answers_of(s).waiting(msg_id)


def worth_asking(stored_message) -> bool:
    """Should the phone be asked for the media of a message with no record? Yes
    when the store holds a media message, or no such message at all (the app
    has it from an older store and sends us only its id); never for a text."""
    if stored_message is None:
        return True
    return media_retry.missing_record_answer(stored_message)[0] == 410


def can_ask(client) -> bool:
    return callable(getattr(client, "build_unavailable_message_request", None)) and \
        callable(getattr(client, "send_peer_message", None))


def request_jids(parsed, me: str):
    """(chat, sender) whatsmeow JIDs, as text, of a serialized id parsed by
    `media_retry.parse_serialized`: the sender is whoever wrote the message
    (this account for its own, the author in a group, else the chat)."""
    from_me, chat, _, author = parsed
    chat_jid = msgmap.jid_whatsmeow(chat)
    if from_me:
        sender = me
    elif author:
        sender = msgmap.jid_whatsmeow(author)
    else:
        sender = chat_jid
    return chat_jid, sender


def _jid(text):
    from neonize.utils import build_jid
    user, _, server = text.partition("@")
    return build_jid(user.split(":")[0], server)


def ask_phone(s, parsed, timeout=None):
    """Blocking: asks the phone for the message and waits until the event
    handler has stored it; returns its media record or None. Raises
    `media_retry.PhoneDidNotAnswer` when nothing came back in time."""
    timeout = TIMEOUT if timeout is None else timeout
    msg_id = parsed[2]
    chat, sender = request_jids(parsed, s.me)
    answers = answers_of(s)
    slot = answers.expect(msg_id)
    try:
        client = s.client
        request = client.build_unavailable_message_request(_jid(chat), _jid(sender), msg_id)
        client.send_peer_message(request)
        if not slot["event"].wait(timeout):
            raise media_retry.PhoneDidNotAnswer(
                "the phone did not send the message again")
    finally:
        answers.forget(msg_id, slot)
    return s.db.media_record(msg_id)


async def record_async(s, msgid, timeout=None):
    """The media record of a stored message that has none, after asking the
    phone; None when it cannot be asked or sent no media."""
    import asyncio
    parsed = media_retry.parse_serialized(msgid)
    if parsed is None or s.client is None or not can_ask(s.client) or not s.me:
        return None
    log.info("media placeholder: asking the phone for a message without media details")
    try:
        return await asyncio.get_running_loop().run_in_executor(
            None, ask_phone, s, parsed, timeout)
    except media_retry.PhoneDidNotAnswer:
        raise
    except Exception as error:
        log.info("media placeholder: could not ask (%s)", type(error).__name__)
        return None
