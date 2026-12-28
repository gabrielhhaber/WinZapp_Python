"""The advanced chat privacy of a conversation: whether the messages may be
exported, saved automatically or shown to AI features. WhatsApp shows it in the
chat's information.

A group's comes from the server with the group's data (`group_query`), so it is
asked when it is wanted. A person's chat has it only in what the two devices
send each other, so the bridge keeps it (chats.privacy / privacy_ts), from
everything that tells it, as WhatsApp Web does (WAWebLimitSharingProtoUtils,
WAWebParseProtocolLimitSharingMessageProto, read over CDP on 2026-12-26):

- the history sync (`Conversation.limitSharing` and its timestamp);
- the notice of a change (a protocolMessage, or one inside
  `limitSharingMessage` / `acp2SettingMessage`);
- the setting every message carries (`messageContextInfo.limitSharingV2`).

WhatsApp is replacing it with "restricted chat" (ACP2Setting), sent the same
three ways in fields of its own. It tells one thing to the person, so it is
kept as one setting here.

The newest setting wins, by its own timestamp in milliseconds. One with no
timestamp, or dated after the message that brought it, says nothing. A chat
whose setting never arrived is unknown, never "off".

The functions at the top are pure (test_advanced_privacy.py).
"""
import logging

import msgmap
import raw_queries as rq

log = logging.getLogger("bridge")

#: How much later than its message a setting may be dated (WhatsApp Web's).
DRIFT_SECONDS = 60


def _setting(on, when, sent_at=None):
    """(on, milliseconds), or None when the setting has no believable date."""
    when = int(when or 0)
    if when <= 0 or (sent_at and when // 1000 > sent_at + DRIFT_SECONDS):
        return None
    return bool(on), when


def _settings_in(holder, limit_field, sent_at=None):
    """The settings `holder` carries, in its older and its newer field."""
    if holder.HasField(limit_field):
        value = getattr(holder, limit_field)
        if value.HasField("sharingLimited"):
            yield _setting(value.sharingLimited, value.limitSharingSettingTimestamp, sent_at)
    if holder.HasField("acp2Setting") and holder.acp2Setting.HasField("enabled"):
        yield _setting(holder.acp2Setting.enabled, holder.acp2Setting.settingTimestamp, sent_at)


def newest(*settings):
    """The setting with the highest timestamp (on, when two have it); None when
    there is none."""
    return max((s for s in settings if s), key=lambda s: (s[1], s[0]), default=None)


def in_message(message, sent_at=None):
    """What a received or sent message states of its chat's setting, or None."""
    if message is None:
        return None
    found = []
    inner = msgmap.unwrap(message)
    holder = inner
    for wrapper in ("limitSharingMessage", "acp2SettingMessage"):
        if inner.HasField(wrapper):
            holder = getattr(inner, wrapper).message
    if holder.HasField("protocolMessage"):
        found += _settings_in(holder.protocolMessage, "limitSharing", sent_at)
    for carrier in (message, inner):
        if carrier.HasField("messageContextInfo"):
            found += _settings_in(carrier.messageContextInfo, "limitSharingV2", sent_at)
    return newest(*found)


def in_history(conversation):
    """The setting of a conversation of the history sync, or None."""
    old = new = None
    if conversation.HasField("limitSharing"):
        old = _setting(conversation.limitSharing, conversation.limitSharingSettingTimestamp)
    if conversation.HasField("acp2Setting") and conversation.acp2Setting.HasField("enabled"):
        new = _setting(conversation.acp2Setting.enabled, conversation.acp2Setting.settingTimestamp)
    return newest(old, new)


def group_query(group) -> dict:
    """whatsmeow's own group query, raw: its GroupInfo leaves these nodes out."""
    return {"namespace": "w:g2", "type": "get", "to": group,
            "content": [rq.node("query", {"request": "interactive"})]}


def in_group(answer):
    """True or False from a group_query answer, None when it has no group.
    WhatsApp says it with a node that is there only while it is on."""
    group = rq.child(answer, "group")
    if group is None:
        return None
    return any(rq.child(group, tag) is not None
               for tag in ("limit_sharing_enabled", "limit_companion_sharing_enabled"))


class AdvancedPrivacy:
    """`Session` methods that keep and read a person's chat setting (it also
    inherits chat_aliases.ChatAlias)."""

    def chat_privacy(self, jid):
        """True, False or None (unknown). Blocks on a neonize call."""
        keys = self.chat_keys(jid) or [jid]
        setting = newest(*(self.db.chat_privacy(key) for key in keys))
        return setting[0] if setting else None

    def observe_privacy(self, jid, message, sent_at=None):
        """A message of a person's chat that states the setting updates it."""
        if not str(jid or "").endswith(("@s.whatsapp.net", "@lid")):
            return
        setting = in_message(message, sent_at)
        if setting is None:
            return
        kept = self.db.chat_privacy(jid)
        if kept and kept[1] >= setting[1]:
            return      # every message repeats it: no write, no question to neonize
        # Only a stored chat is updated: a notice alone must not list an empty
        # one, and the chat's next message says the setting again.
        self.db.set_chat_privacy([(key, *setting) for key in self.chat_keys(jid) or [jid]])

    def history_privacy(self, conversations):
        """The settings of (jid, Conversation) pairs of a history block, whose
        chats are already stored."""
        rows = []
        for jid, conversation in conversations:
            setting = in_history(conversation) if jid.endswith(("@s.whatsapp.net", "@lid")) else None
            if setting:
                rows.append((jid, *setting))
        if rows:
            self.db.set_chat_privacy(rows)
