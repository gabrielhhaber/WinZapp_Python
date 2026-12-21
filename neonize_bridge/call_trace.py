"""One line in bridge.log for every call event WhatsApp sends.

neonize drops an event nobody registered without a word, so a call that went
wrong in one of them (a pre-accept that never came, a refusal, a stanza this
whatsmeow does not know) left nothing to look for. Each of the ten call events
now writes one line, whatever the bridge does with it afterwards:

    call event CallPreAccept: id=...9F3C21 from=...88@lid device=3 \
platform=android/2.26.1 video=no group=no <preaccept call-creator call-id>[<audio enc>]

`register_events` takes the events nothing else handles; the offer, the accept
and the end are registered by calls.py, which calls `trace` first (neonize
keeps ONE handler per type). It only writes: no state, nothing sent.

bridge.log goes around in bug reports, so the stanza is described and never
copied: names of tags and attributes, the size of the binary parts (they carry
keys and network addresses) and the value of the few attributes in SAFE_VALUES.
"""
import logging
import re

from redaction import redact

log = logging.getLogger("bridge")

# Attributes whose value is a word of the protocol, never someone's data.
SAFE_VALUES = frozenset({"type", "media", "reason", "state", "enc", "joinable"})
_WORD = re.compile(r"[A-Za-z][A-Za-z_-]{0,31}|\d{1,4}")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_:.-]{0,39}")
_VERSION = re.compile(r"[A-Za-z0-9_.-]{1,24}")
MAX_STRUCTURE = 600         # characters: a group's roster has one node per device
MAX_DEPTH = 6


def short_id(call_id) -> str:
    """The end of a call's id: enough to tell which lines are of one call."""
    text = str(call_id or "")
    return f"...{text[-6:]}" if text else "?"


def attributes(node):
    """Every (name, text) of the node and its descendants. A JID comes in its
    own field of the attribute, not in `text`."""
    for a in node.Attrs:
        yield a.name, _value(a)
    for child in node.Nodes:
        yield from attributes(child)


def structure(node) -> str:
    """The node's shape: `<offer call-id media=audio>[<audio enc> <video>]`."""
    text = _shape(node, 0)
    return text if len(text) <= MAX_STRUCTURE else text[:MAX_STRUCTURE] + "..."


def describe(kind, e) -> str:
    """The line of the event `e` (a neonize message)."""
    if kind == "FBCallEvent":
        return (f"call event {kind}: id={short_id(e.ID)} from={_who(e.From)} "
                f"type={_safe(e.CallType)} event={_safe(e.EventType)}")
    meta = getattr(e, "basicCallMeta", None) or getattr(e, "CallMeta", None)
    node = getattr(e, "node", None) if meta is None else getattr(e, "data", None)
    found = list(attributes(node)) if node is not None else []
    first = {}
    for name, value in found:
        if value:
            first.setdefault(name, value)
    if meta is not None:
        parts = [f"id={short_id(meta.callID)}", f"from={_who(getattr(meta, 'from', None))}"]
    else:
        parts = [f"id={short_id(first.get('call-id'))}", f"from={redact(first.get('from'))}"]
    remote = getattr(e, "callRemoteMeta", None)
    if remote is not None:
        parts.append(f"platform={_safe(getattr(remote, 'remotePlatform', ''), _VERSION)}"
                     f"/{_safe(getattr(remote, 'remoteVersion', ''), _VERSION)}")
    if hasattr(e, "reason"):
        parts.append(f"reason={_safe(e.reason)}")
    if node is not None:
        video = _has_tag(node, "video") or first.get("media") == "video"
        parts.append(f"video={'yes' if video else 'no'}")
        parts.append(f"group={'yes' if 'group-jid' in first else 'no'}")
        parts.append(structure(node))
    return f"call event {kind}: " + " ".join(parts)


def trace(kind, e):
    """Writes the line; a stanza it cannot read never disturbs the call."""
    try:
        log.info("%s", describe(kind, e))
    except Exception as error:
        log.warning("call event %s: could not be described (%s)", kind, type(error).__name__)


def register_events(cli):
    """The call events the bridge does nothing else with."""
    import neonize.events as nev

    def tracer(kind):
        return lambda c, e: trace(kind, e)

    cli.event(nev.CallPreAcceptEv)(tracer("CallPreAccept"))
    cli.event(nev.CallTransportEv)(tracer("CallTransport"))
    cli.event(nev.CallOfferNoticeEv)(tracer("CallOfferNotice"))
    cli.event(nev.CallRelayLatencyEV)(tracer("CallRelayLatency"))
    cli.event(nev.CallRejectEv)(tracer("CallReject"))
    cli.event(nev.UnknownCallEventEV)(tracer("UnknownCallEvent"))
    cli.event(nev.FBCallEventEv)(tracer("FBCallEvent"))


def _value(a) -> str:
    if a.text:
        return a.text
    jid = getattr(a, "jid", None)
    if jid is not None and getattr(jid, "User", ""):
        return f"{jid.User}@{jid.Server}"
    return str(getattr(a, "integer", "") or "")


def _who(jid) -> str:
    user = getattr(jid, "User", "") if jid is not None else ""
    if not user:
        return "?"
    return f"{redact(f'{user}@{jid.Server}')} device={getattr(jid, 'Device', 0)}"


def _safe(value, pattern=_WORD) -> str:
    text = str(value or "")
    if not text:
        return "-"
    return text if pattern.fullmatch(text) else "(hidden)"


def _has_tag(node, tag) -> bool:
    return node.Tag == tag or any(_has_tag(child, tag) for child in node.Nodes)


def _shape(node, depth) -> str:
    words = [_safe(node.Tag, _NAME)]
    for a in sorted(node.Attrs, key=lambda a: a.name):
        name = _safe(a.name, _NAME)
        words.append(f"{name}={_safe(_value(a))}" if a.name in SAFE_VALUES else name)
    size = len(getattr(node, "Bytes", b"") or b"")
    if size:
        words.append(f"{size}B")
    text = f"<{' '.join(words)}>"
    if not node.Nodes:
        return text
    if depth >= MAX_DEPTH:
        return text + "[...]"
    return f"{text}[{' '.join(_shape(child, depth + 1) for child in node.Nodes)}]"
