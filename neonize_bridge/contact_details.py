"""What the contact information window shows beyond `contact/:phone`: the
username, the blue verified badge, who manages the chat and the business
profile. `contact-details/:contactId` answers the body of WinZapp's route on
WPPConnect (contactDetailsController.ts), so the client reads one shape.

Two IQs, both of WhatsApp Web's own (read over CDP on 2026-12-26):

- a usync query for <business><verified_name/></business>, <username/> and
  <devices/>: verified_level "high" is the blue badge; actual_actors and
  host_storage say who holds the messages (WAWebPrivacyModeSystemMsg); a
  device with is_hosted means a business on Meta's cloud;
- the w:biz business profile (biz_iq.py), only for a business.

`advancedPrivacy` comes from advanced_privacy.py: what the bridge kept of a
person's chat, or the group's data; None when unknown, which is never told as
"off". A group has only that one. The rest of a person's answer is kept for
DETAILS_TTL, so opening the window again asks nothing.
The pure functions are at the top (tested in test_contact_details.py). Not run
against a real account.
"""
import asyncio
import logging
import secrets
import time

from aiohttp import web

import advanced_privacy
import commerce_common as cc
import msgmap
import raw_queries as rq

log = logging.getLogger("bridge")

DETAILS_TTL = 600
MAX_ENTRIES = 200


def details_query(jid, sid=None) -> dict:
    """The usync query of one person, by @lid or by number."""
    return {"namespace": "usync", "type": "get", "content": [rq.node("usync", {
        "sid": sid or secrets.token_hex(8), "index": "0", "last": "true",
        "mode": "query", "context": "interactive"}, [
            rq.node("query", None, [
                rq.node("business", None, [rq.node("verified_name")]),
                rq.node("devices", {"version": "2"}),
                rq.node("username")]),
            rq.node("list", None, [rq.node("user", {"jid": rq.jid(jid)})])])]}


def managed_by(verified_name, hosted) -> str | None:
    """"meta", "partner" or None, by WhatsApp Web's getReducedPrivacyMode
    (actors: 1 the business, 2 a provider, 3 a group's; storage: 1 the
    business's own, 2 Meta's)."""
    if hosted:
        return "meta"
    actors, storage = rq.attr(verified_name, "actual_actors"), rq.attr(verified_name, "host_storage")
    if not actors or not storage or (actors, storage) == ("1", "1") or actors == "3":
        return None
    return "meta" if storage == "2" else "partner"


def parse_person(response) -> dict:
    """The person of a details_query answer, with `isBusiness`."""
    user = rq.child(rq.child(rq.child(response, "usync"), "list"), "user")
    business = rq.child(user, "business")
    name = rq.child(business, "verified_name")
    devices = rq.child(rq.child(user, "devices"), "device-list")
    hosted = any(rq.attr(d, "is_hosted") == "true" for d in rq.children(devices, "device"))
    username = rq.child(user, "username")
    return {"username": "" if rq.child(username, "error") else rq.text(username).strip(),
            "verified": rq.attr(name, "verified_level") == "high",
            "managedBy": managed_by(name, hosted),
            "isBusiness": name is not None}


def business_body(profile) -> dict:
    """A parsed business profile (biz_iq) in the route's shape."""
    days = {}
    for entry in (profile.get("businessHours") or {}).get("config") or ():
        day = days.setdefault(entry["day_of_week"], {
            "day": entry["day_of_week"], "mode": entry["mode"], "ranges": []})
        if entry["mode"] == "specific_hours":
            day["ranges"].append([entry["open_time"], entry["close_time"]])
    return {"categories": [c["localized_display_name"] for c in profile.get("categories") or ()
                           if c["localized_display_name"]],
            "description": profile.get("description") or "",
            "address": profile.get("address") or "",
            "email": profile.get("email") or "",
            "websites": [w["url"] for w in profile.get("website") or () if w["url"]],
            "hours": list(days.values()),
            "memberSince": profile.get("memberSinceText") or ""}


def read_details(client, jid) -> tuple:
    """(the route's `response` for one person, whether nothing is missing from
    it). Runs on a thread."""
    person = parse_person(rq.send_iq(client, details_query(jid)))
    business, whole = None, True
    if person.pop("isBusiness"):
        try:
            business = business_body(cc.seller_profile(client, jid))
        except Exception as error:      # the rest is still worth showing, not keeping
            whole = False
            log.warning("contact-details: business profile not read (%s)", type(error).__name__)
    return {**person, "advancedPrivacy": None, "business": business}, whole


def group_details(client, group) -> tuple:
    """The same shape for a group, which has only the advanced privacy. Never to
    be kept: an admin can change it at any moment."""
    answer = rq.send_iq(client, advanced_privacy.group_query(group))
    return {"username": "", "verified": False, "managedBy": None, "business": None,
            "advancedPrivacy": advanced_privacy.in_group(answer)}, False


def register_routes(r, *, session, ok):
    """Wire the route to the aiohttp router `r`."""
    kept = {}                   # (session, jid) -> (when, answer)

    async def contact_details(req):
        s = session(req)
        jid = msgmap.jid_whatsmeow(req.match_info["jid"].replace("~", ""))
        group = jid.endswith("@g.us")
        if not group and jid.partition("@")[2] not in ("s.whatsapp.net", "lid"):
            return web.json_response({"status": "error", "code": "invalid_contact"}, status=400)
        loop = asyncio.get_running_loop()
        found = kept.get((s.name, jid))
        if found is None or time.monotonic() - found[0] > DETAILS_TTL:
            if not rq.ready(s):
                return web.json_response({"status": "error", "code": "unavailable"}, status=503)
            try:
                answer, keep = await loop.run_in_executor(
                    None, group_details if group else read_details, s.client, jid)
            except Exception as error:
                log.warning("contact-details failed (%s)", type(error).__name__)
                return web.json_response({"status": "error", "code": "contact_details_failed"},
                                         status=500)
            if group:
                return ok(status="success", response=answer)
            kept.pop((s.name, jid), None)
            found = (time.monotonic(), answer)
            if keep:
                while len(kept) >= MAX_ENTRIES:
                    del kept[next(iter(kept))]          # the oldest
                kept[(s.name, jid)] = found
        privacy = await loop.run_in_executor(None, s.chat_privacy, jid)
        # None here is "no message ever brought it", not a question left without
        # an answer: the client may export such a chat (core/chat_export.py).
        return ok(status="success", response={
            **found[1], "advancedPrivacy": privacy, "advancedPrivacySource": "messages"})

    r.add_get("/api/{tok}/contact-details/{jid}", contact_details)
