"""When each shared value was chosen, and removals that must outlive the app.

A write of global/app.json or of a key vault can happen long after the person
acted (held by core/write_behind.py, or retried). Every such change carries the
time of the action, the file remembers it per value, and an older change never
replaces a newer one.

A removed key or a withdrawn consent is also recorded in its own small file
before anything else happens. That needs no shared lock, so it can always be
done; reads apply it at once, and the file goes away only when the real one
holds it.

See docs/reference/settings-persistence.md.
"""

import hashlib
import json
import logging
import os
import time
import uuid

_ABSENT = object()
_JOURNAL_DIR = "pending_removals"


def is_newer(stamp, at, now=None) -> bool:
    """True if a value stamped *stamp* was chosen after *at*. A stamp from the
    future is a clock that was set back, and holds nothing back."""
    if not isinstance(stamp, (int, float)):
        return False
    now = time.time() if now is None else now
    return at < stamp <= now


def member(value) -> str:
    """The name of a list member in a stamp path."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _is_set(path) -> bool:
    """Lists that are sets, merged member by member. Every other list is one
    value: a key binding or a provider order mixed from two choices is neither."""
    name = path[-1] if path else ""
    return name.startswith("consented") or name in ("disabled", "transcription_external_models")


def _is_one_value(path) -> bool:
    """A key binding: {"vk", "mod"} or [modifiers, key]."""
    return len(path) == 2 and path[0] in ("keyboard_shortcuts", "virtual_buffer_hotkeys")


def merge(current, proposed, stamps: dict, at: float, path=()):
    """*proposed* over *current*, value by value, for a change made at *at*.

    Dicts are merged key by key and sets member by member, so only what the
    change really differs in counts, and one newer value does not hold back the
    rest. *stamps* is updated in place.
    """
    either = [v for v in (current, proposed) if v is not _ABSENT]
    if either and all(isinstance(v, dict) for v in either) and not _is_one_value(path):
        old = {} if current is _ABSENT else current
        new = {} if proposed is _ABSENT else proposed
        result = {}
        for key in list(old) + [k for k in new if k not in old]:
            value = merge(old.get(key, _ABSENT), new.get(key, _ABSENT), stamps, at,
                          path + (key,))
            if value is not _ABSENT:
                result[key] = value
        return _ABSENT if proposed is _ABSENT and not result else result
    if either and all(isinstance(v, list) for v in either) and _is_set(path):
        old = [] if current is _ABSENT else current
        new = [] if proposed is _ABSENT else proposed
        had = {member(v): v for v in old}
        has = {member(v): v for v in new}
        kept = dict(had)
        for name in [*had, *(n for n in has if n not in had)]:
            if (name in had) != (name in has) and stamp(stamps, path + ("[]", name), at):
                if name in has:
                    kept[name] = has[name]
                else:
                    del kept[name]
        result = [kept[n] for n in has if n in kept] + \
            [v for n, v in kept.items() if n not in has]
        return _ABSENT if proposed is _ABSENT and not result else result
    if current is _ABSENT and proposed is _ABSENT:
        return _ABSENT
    if current is not _ABSENT and proposed is not _ABSENT and current == proposed:
        return current
    return proposed if stamp(stamps, path, at) else current


def stamp(stamps: dict, path, at: float) -> bool:
    """Record that *path* was chosen at *at*, unless it was chosen later."""
    name = json.dumps(path, ensure_ascii=False)
    if is_newer(stamps.get(name), at):
        return False
    stamps[name] = at
    return True


_FORGET_ATTEMPTS = 5
_FORGET_PAUSE = 0.05


# ── Removals on disk ──────────────────────────────────────────────────────────

def record_removal(directory, target: str, data: dict, at: float) -> str:
    """Write down that *data* must be removed from *target*. Returns the path.
    Raises OSError: the caller must then say the removal was not saved."""
    folder = os.path.join(str(directory), _JOURNAL_DIR)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{target}--{int(at * 1000):016d}-{uuid.uuid4().hex}.json")
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump({"at": at, **data}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def pending_removals(directory, target: str) -> list:
    """[(path, entry)] still owed to *target*, oldest first."""
    folder = os.path.join(str(directory), _JOURNAL_DIR)
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return []
    found = []
    for name in names:
        if not (name.startswith(target + "--") and name.endswith(".json")):
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, "r", encoding="utf-8") as stream:
                entry = json.load(stream)
            float(entry["at"])
        except FileNotFoundError:
            continue  # another account has just written it out
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logging.error("[settings] a pending removal could not be read: %s",
                          type(exc).__name__)
            continue
        found.append((path, entry))
    return found


def forget_removal(path: str) -> None:
    # On Windows a file another account (or a poller) has open for reading
    # refuses the delete for a moment: try a few times before giving up.
    for attempt in range(_FORGET_ATTEMPTS):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if attempt + 1 < _FORGET_ATTEMPTS:
                time.sleep(_FORGET_PAUSE)
                continue
            # applied again later, which changes nothing
            logging.warning("[settings] a written removal could not be cleared: %s",
                            type(exc).__name__)
