"""Shift+F5: resync one conversation, like F5 does for all of them.

F5 wipes every local chat and message and syncs from scratch. For a single
conversation the same wipe would throw away history older than the one page
get-messages returns -- history WhatsApp Web may no longer hold -- and would
leave the conversation empty if the request failed. So the conversation is
fetched first, through the normal sync_chat_messages() path, and only then are
local rows the server no longer has removed, and only where the server spoke.

Which local rows the answer can speak for follows the rules the open-chat
deletion mirror learned the hard way (core/remote_deletions.py,
comparable_local_records()), reused rather than restated:

- only real content (is_countable_message): a reaction, a system event or an
  edit event is not something get-messages lists under that id;
- never a synthetic id (`_rxn_<target>...` is how WinZapp stores a reaction --
  a review caught the first version of this deleting reactions for good);
- only strictly newer than the oldest message returned: another message
  sharing that second is not proof of anything;
- never newer than the newest one returned (it arrived while the request was
  in flight), and never a local-only record (sending, failed, cancelled);
- at most MAX_MIRRORED_DELETIONS at once (deletions_to_apply()): the window is
  min..max of whatever came back, so one stray old message in the answer
  stretches it over history the page never covered, and everything in between
  would look deleted. The periodic mirror caps the same way
  (core/remote_reconcile.py, split_deletions()); a single keypress is not a
  second read that could confirm a bigger batch, so it is left alone.
"""

import json

from core.message_time import message_seconds
from core.remote_deletions import comparable_local_records
from core.remote_reconcile import MAX_MIRRORED_DELETIONS

#: Flags that mark a record WinZapp created and the server cannot know about.
_LOCAL_ONLY_FLAGS = ("_local_pending", "_send_failed", "_cancelled_awaiting_id")


def _record_id(record) -> str:
    return ((record or {}).get("key") or {}).get("id") or ""


def stale_ids_in_fetched_window(records, fetched_ids, is_content=lambda r: True) -> list:
    """Ids of *records* the server contradicts: inside its window, not returned.

    *records* is the conversation after the sync merged the fetched page into
    it; *fetched_ids* are the ids get-messages returned; *is_content* is the
    caller's is_countable_message. Empty when nothing was fetched -- no answer
    is never a reason to delete.
    """
    fetched_ids = {i for i in (fetched_ids or ()) if i}
    fetched_ts = [message_seconds(r) for r in records or () if _record_id(r) in fetched_ids]
    fetched_ts = [ts for ts in fetched_ts if ts]
    if not fetched_ts:
        return []
    oldest, newest = min(fetched_ts), max(fetched_ts)
    candidates = comparable_local_records(
        list(records or ()), 0, float("inf"), oldest, is_content)
    return [
        _record_id(r) for r in candidates
        if _record_id(r) not in fetched_ids
        and message_seconds(r) <= newest
        and not any(r.get(flag) for flag in _LOCAL_ONLY_FLAGS)
    ]


def deletions_to_apply(stale) -> list:
    """The part of *stale* one Shift+F5 may delete: all of it, or nothing.

    More than MAX_MIRRORED_DELETIONS apparent deletions from one answer is far
    likelier to be a window stretched by an outlier than a real clean-up on the
    phone, and a local copy deleted by mistake is gone for good.
    """
    stale = list(stale or ())
    return stale if len(stale) <= MAX_MIRRORED_DELETIONS else []


def record_fingerprints(records) -> dict:
    """id -> what the record says, to tell a Shift+F5 that changed a message
    under its own id (a waiting placeholder decrypted, an edit applied) from
    one that changed nothing. Content only: an ack or a local flag moving is
    not what the user asked about."""
    fingerprints = {}
    for record in records or ():
        if not isinstance(record, dict) or not _record_id(record):
            continue
        fingerprints[_record_id(record)] = json.dumps(
            [record.get("messageType"), record.get("message")],
            sort_keys=True, default=str)
    return fingerprints


def resync_outcome(ok, chat_absent, fetched_ids, known_before, removed,
                   withheld, content_changed) -> str:
    """The i18n key Shift+F5 ends with. Each one is a claim to the user, so
    each is said only when the answer proves it:

    - nothing_remote only on chat_not_found, WhatsApp's own answer. An empty
      page is not one: it is indistinguishable from WhatsApp Web not having
      loaded the chat's history yet, routine right after a reconnect
      (conversation_sync.py), so with local history it is a failure to retry.
    - up_to_date only when nothing arrived, nothing changed under a known id
      and no deletion the server implied was held back (after a profile
      restore, or over the cap): "nothing removed on WhatsApp" is not known
      then, and the neutral "resynced" is said instead.
    """
    if not ok:
        return "resync_conversation_failed"
    if not fetched_ids:
        if chat_absent:
            return "resync_conversation_nothing_remote"
        if known_before:
            return "resync_conversation_failed"
        return "resync_conversation_up_to_date"
    if removed or withheld or content_changed or set(fetched_ids) - set(known_before):
        return "resync_conversation_done"
    return "resync_conversation_up_to_date"
