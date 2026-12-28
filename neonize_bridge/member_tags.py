"""Member tags: the short text each member of a group writes about themselves,
which WhatsApp shows beside their name. `GET member-tags/:groupId` answers
everyone's and `POST member-tags/:groupId/mine` changes one's own, with the
bodies of WinZapp's routes on WPPConnect (memberTagsController.ts).

No server query lists them: like WhatsApp Web (WAWebHandleMemberLabelChange,
WAWebMemberLabelHistorySync, read over CDP on 2026-12-26) the bridge keeps what
reaches it, in the store's `member_tags`:

- the history sync (`Conversation.participant[].memberLabel`), so an account
  paired before this module knows only the tags changed since;
- a member's change, a protocolMessage GROUP_MEMBER_LABEL_CHANGE.

The newest timestamp wins, whatever the order; a removed tag is kept as an
empty one, so an older notice does not bring it back. Whoever leaves the group
loses theirs, and all of them go when the account leaves.

A person is kept by @lid when it is known, by number otherwise, and the two are
joined when read. The functions at the top are pure (test_member_tags.py). The
change was not sent from a real account; its <meta> node is WhatsApp Web's
(WAWebSendMsgMetaNode).
"""
import base64
import logging
import time
import unicodedata

from aiohttp import web

import groups
import groups_extra
import inputs
import msgmap
import raw_queries as rq
import responses
from loop_threads import in_thread
from proto_access import jid_text

log = logging.getLogger("bridge")

LABEL_CHANGE = 30           # ProtocolMessage.GROUP_MEMBER_LABEL_CHANGE
MIN_LENGTH, MAX_LENGTH = 2, 30
FORBIDDEN = set("·@#$%/~\\")
#: symbols such as emojis, modifiers such as ^, every control character and the
#: marks written over a letter: an accent only passes as part of its letter (NFC)
FORBIDDEN_KINDS = ("So", "Sk", "C", "M")


def valid_tag(text) -> bool:
    """WhatsApp Web's isMemberLabelStrValid: empty (no tag), or 2 to 30
    characters, none of them forbidden or beyond the first plane. Compared with
    it over all of Unicode: they differ only in 20 characters newer than this
    Python's tables."""
    if text == "":
        return True
    if not text.strip() or not MIN_LENGTH <= len(text) <= MAX_LENGTH:
        return False
    return not any(c in FORBIDDEN or c > "\uffff" or unicodedata.category(c).startswith(FORBIDDEN_KINDS)
                   for c in text)


def change_in(message):
    """(tag, seconds) of a member's change of their own tag, or None."""
    if message is None:
        return None
    inner = msgmap.unwrap(message)
    if not inner.HasField("protocolMessage"):
        return None
    notice = inner.protocolMessage
    if int(notice.type) != LABEL_CHANGE or not notice.HasField("memberLabel"):
        return None
    return _tag_of(notice.memberLabel)


def _tag_of(label):
    when = int(label.labelTimestamp or 0)
    return (label.label, when) if when > 0 and valid_tag(label.label) else None


def in_history(conversation) -> list:
    """(member, tag, seconds) of a group of the history sync."""
    found = []
    for person in conversation.participant:
        tag = _tag_of(person.memberLabel) if person.HasField("memberLabel") else None
        if tag and person.userJID:
            found.append((person.userJID, *tag))
    return found


def person(jid) -> str:
    """A member's address without the device, in whatsmeow's form."""
    return msgmap.jid_whatsmeow(msgmap.jid_wpp(str(jid or "")))


def answer_body(rows, own, other_address) -> dict:
    """The GET route's `response` from the stored rows (who, tag, seconds).
    `own` holds this account's addresses."""
    newest = {}
    for who, tag, when in rows:
        other = other_address(who)
        lid, phone = (who, other) if who.endswith("@lid") else (other, who)
        kept = newest.get(lid or phone)
        if kept is None or when > kept[0]:
            newest[lid or phone] = (when, lid, phone, tag.strip())
    tags = [{"id": msgmap.jid_wpp(lid or phone), "phone": msgmap.jid_wpp(phone), "tag": tag}
            for _when, lid, phone, tag in newest.values() if tag]
    mine = next((tag for _when, lid, phone, tag in newest.values()
                 if tag and (lid in own or phone in own)), "")
    return {"mine": mine, "tags": tags}


def change_request(group, tag, when) -> dict:
    """The send_raw_message request of one's own change."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
    message = Message()
    message.protocolMessage.type = LABEL_CHANGE
    message.protocolMessage.memberLabel.label = tag
    message.protocolMessage.memberLabel.labelTimestamp = int(when)
    return {"to": group, "timeout_ms": 30000,
            "message": base64.b64encode(message.SerializeToString()).decode(),
            "nodes": [rq.node("meta", {"appdata": "member_tag",
                                       "tag_reason": "user_update" if tag else "user_delete"})]}


def change_time(rows, own, now) -> int:
    """The seconds to stamp one's own change with: now, or just after the change
    it replaces. A computer behind the phone's clock would otherwise send a
    change every device takes for an older one."""
    return max([int(now)] + [when + 1 for who, _tag, when in rows if who in own])


def failure_code(text) -> str:
    """The route's code for a failed send. A send that ran out of time, or whose
    connection fell after the message left (whatsmeow's "websocket disconnected
    before message send returned response"), may have arrived, so it is not
    called refused. "websocket not connected" sent nothing."""
    text = str(text or "").lower()
    if groups.info_refusal(text) or "server returned error 403" in text:
        return "not_in_group"
    unknown = ("timed out", "deadline", "disconnected before")
    return "unconfirmed" if any(words in text for words in unknown) else "refused"


STATUS = {"invalid_group": 400, "invalid_tag": 400, "not_in_group": 403, "refused": 409,
          "unavailable": 503, "unconfirmed": 504}


class MemberTags:
    """`Session` methods that keep the tags (it also inherits
    chat_aliases.ChatAlias, which knows a person's other address)."""

    def _member_key(self, jid):
        """The address a member's tag is kept under. May block on neonize."""
        who = person(jid)
        if who.endswith("@s.whatsapp.net"):
            other = self._other_address(who)
            return other if other.endswith("@lid") else who
        return who

    def own_addresses(self) -> set:
        return {person(a) for a in (self.me, self.lid) if a}

    def observe_tag(self, group, sender, message):
        """A received message that changes its sender's tag. True when it did
        carry a change (it is no message of the chat)."""
        change = change_in(message) if str(group or "").endswith("@g.us") else None
        if change is None:
            return False
        self.db.set_member_tags([(group, self._member_key(sender), *change)])
        return True

    def history_tags(self, conversations):
        """The tags in the (jid, Conversation) pairs of a history block."""
        rows = [(jid, self._member_key(who), tag, when)
                for jid, conversation in conversations if jid.endswith("@g.us")
                for who, tag, when in in_history(conversation)]
        if rows:
            self.db.set_member_tags(rows)

    def tags_after_leaving(self, event):
        """GroupInfoEv: whoever left takes their tag along."""
        group = person(jid_text(getattr(event, "JID", None)))
        gone = {person(jid_text(j)) for j in getattr(event, "Leave", ())} - {"@s.whatsapp.net"}
        if not gone or not group.endswith("@g.us"):
            return
        if gone & self.own_addresses():
            self.db.drop_member_tags(group)
        else:
            # Under either address: the @lid may have become known after the tag.
            others = {self._other_address(j) for j in gone} - {""}
            self.db.drop_member_tags(group, gone | others)

    def member_tags(self, group) -> dict:
        """The GET route's `response`. Blocks on the store and on neonize."""
        return answer_body(self.db.member_tags(group), self.own_addresses(), self._other_address)


def register_routes(r, *, session, ok):
    """Wire the routes to the aiohttp router `r`."""

    def refuse(code):
        return web.json_response({"status": "error", "code": code}, status=STATUS[code])

    def group_of(req):
        group = groups_extra.group_jid(req.match_info["group"].replace("~", ""))
        return group if group.endswith("@g.us") else ""

    async def read(req):
        group = group_of(req)
        if not group:
            return refuse("invalid_group")
        return ok(status="success", response=await in_thread(session(req).member_tags, group))

    async def change(req):
        s, group = session(req), group_of(req)
        if not group:
            return refuse("invalid_group")
        tag = (await inputs.json_object(req)).get("tag")
        if not isinstance(tag, str) or not valid_tag(tag.strip()):
            return refuse("invalid_tag")
        tag = tag.strip()
        if not responses.connected(s) or not rq.build_has(s.client, "send_raw_message", "SendRawMessage"):
            return refuse("unavailable")
        kept = await in_thread(s.db.member_tags, group)
        when = change_time(kept, s.own_addresses(), time.time())
        try:
            sent = await in_thread(s.client.send_raw_message, change_request(group, tag, when))
            problem = "" if (sent or {}).get("id") else str((sent or {}).get("error") or "no answer")
        except Exception as error:
            problem = str(error) or type(error).__name__
        if problem:
            code = failure_code(problem)
            log.info("member tag not changed (%s)", code)
            return refuse(code)
        own = s.lid or s.me
        if own:
            await in_thread(s.db.set_member_tags, [(group, person(own), tag, when)])
        return ok(status="success", response={"done": True})

    r.add_get("/api/{tok}/member-tags/{group}", read)
    r.add_post("/api/{tok}/member-tags/{group}/mine", change)
