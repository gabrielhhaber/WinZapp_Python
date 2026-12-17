"""Changes to the install-wide files as data: what was done, and when.

A change to global/app.json or to a key vault can reach the file long after the
person made it (held by core/write_behind.py, or retried). So a change is kept
as operations on single values, written down before anything else happens, and
applied with two rules: an older change never replaces a newer one, and a value
that was never stamped and is no longer what the person saw (written by a build
that records no times) is left alone.

"When" is a time that only goes up (next_time()), so a clock set back does not
reorder two choices.

See docs/reference/settings-persistence.md.
"""

import copy
import hashlib
import json
import logging
import math
import os
import time
import uuid

_ABSENT = object()
_FOLDER = "pending_changes"
#: Operations that take something back: never skipped for the value's sake.
_WITHDRAWALS = ("remove", "withdraw")


def next_time(latest: float = 0.0) -> float:
    """Now, but after *latest*: the newest change already known."""
    return max(time.time(), math.nextafter(latest, math.inf))


def is_newer(stamp, at) -> bool:
    """True if a value stamped *stamp* was chosen after *at*."""
    return isinstance(stamp, (int, float)) and stamp > at


def member(value) -> str:
    """The name of a list member in a stamp path. An entry with an id keeps it
    when its contents change."""
    if isinstance(value, dict) and isinstance(value.get("id"), str):
        value = {"id": value["id"]}
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _is_set(path) -> bool:
    """Lists that are sets, changed member by member. Every other list is one
    value: a key binding or a provider order mixed from two choices is neither."""
    name = path[-1] if path else ""
    return name.startswith("consented") or name in ("disabled", "transcription_external_models")


def _repeats(value) -> bool:
    """A list holding one member twice (a hand edit) is kept as it is written."""
    return value is not _ABSENT and len({member(v) for v in value}) != len(value)


def _is_one_value(path) -> bool:
    """A key binding: {"vk", "mod"} or [modifiers, key]."""
    return len(path) == 2 and path[0] in ("keyboard_shortcuts", "virtual_buffer_hotkeys")


def _nested(old, new, kind) -> bool:
    """Whether two values are compared part by part: both of *kind*, or one
    absent and the other a non-empty one."""
    either = [v for v in (old, new) if v is not _ABSENT]
    return all(isinstance(v, kind) for v in either) and (len(either) == 2 or bool(either[0]))


def diff(old, new, path) -> list:
    """The operations that turn *old* into *new*, each [kind, path, value, was]."""
    if _nested(old, new, dict) and not _is_one_value(path):
        old = {} if old is _ABSENT else old
        new = {} if new is _ABSENT else new
        operations = []
        for key in list(old) + [k for k in new if k not in old]:
            operations += diff(old.get(key, _ABSENT), new.get(key, _ABSENT), [*path, key])
        return operations
    if _nested(old, new, list) and _is_set(path) and not (_repeats(old) or _repeats(new)):
        had = {member(v): v for v in ([] if old is _ABSENT else old)}
        has = {member(v): v for v in ([] if new is _ABSENT else new)}
        return ([["remove", list(path), v, True] for n, v in had.items() if n not in has]
                + [["add", list(path), v, n in had] for n, v in has.items() if had.get(n) != v])
    if old is new is _ABSENT or (old is not _ABSENT and new is not _ABSENT and old == new):
        return []
    was = [] if old is _ABSENT else [copy.deepcopy(old)]
    if new is _ABSENT:
        return [["delete", list(path), None, was]]
    return [["set", list(path), copy.deepcopy(new), was]]


def apply_operations(data: dict, operations, stamps: dict, at: float) -> None:
    """Apply *operations*, made at *at*, to *data*; *stamps* is updated."""
    for kind, path, value, was in operations:
        in_set = kind in ("add", "remove")
        name = json.dumps([*path, "[]", member(value)] if in_set else path, ensure_ascii=False)
        if is_newer(stamps.get(name), at):
            continue
        parent = data
        for key in path[:-1]:
            if not isinstance(parent.get(key), dict):
                parent[key] = {}
            parent = parent[key]
        current = parent.get(path[-1], _ABSENT)
        if name not in stamps and kind not in _WITHDRAWALS:
            # Never stamped and not what was there when the person acted: a
            # build that records no times wrote it, after or unaware of this.
            if in_set:
                there = isinstance(current, list) and member(value) in map(member, current)
                unchanged = there == was
            else:
                unchanged = current == was[0] if was else current is _ABSENT
            if not unchanged:
                continue
        stamps[name] = at
        if in_set:
            items = list(current) if isinstance(current, list) else []
            names = [member(v) for v in items]
            where = names.index(member(value)) if member(value) in names else len(items)
            items = [v for v, n in zip(items, names) if n != member(value)]
            if kind == "add":
                items.insert(where, copy.deepcopy(value))
            parent[path[-1]] = items
        elif kind == "delete":
            parent.pop(path[-1], None)
        else:
            parent[path[-1]] = copy.deepcopy(value)


_FORGET_ATTEMPTS = 5
_FORGET_PAUSE = 0.05


# ── Changes on disk until they are in the real file ──────────────────────────

def create_once(path: str, content: bytes) -> None:
    """Make *path* holding *content*, whole, unless it is already there."""
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows refuses to rename over a file; elsewhere a link does.
        (os.rename if os.name == "nt" else os.link)(tmp, path)
    except FileExistsError:
        pass  # another account made it first
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

def folder(directory) -> str:
    return os.path.join(str(directory), _FOLDER)


def record(directory, target: str, content: bytes, at: float, *, durable: bool) -> str:
    """Keep *content*, a change to *target*. Returns its path; raises OSError.

    It outlives the process as soon as this returns. *durable* also waits for
    the disk, for what must not be lost even with the power."""
    where = folder(directory)
    os.makedirs(where, exist_ok=True)
    path = os.path.join(where, f"{target}--{int(at * 1e6):020d}-{uuid.uuid4().hex}.change")
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as stream:
            stream.write(content)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


#: (folder, suffix) of the changes waiting to be put in a file.
PENDING = (_FOLDER, ".change")
#: The build before this one wrote down removals only, as plain JSON, here.
#: An update must not leave them unapplied.
PREVIOUS_REMOVALS = ("pending_removals", ".json")


def recorded(directory, target: str, decode, kept=PENDING) -> list:
    """[(path, decode(content))] still owed to *target*, oldest first. A file
    that cannot be decoded is set aside and logged, once. *kept*: (folder,
    suffix) of the files to read."""
    where, suffix = os.path.join(str(directory), kept[0]), kept[1]
    try:
        names = sorted(os.listdir(where))
    except FileNotFoundError:
        return []
    found = []
    for name in names:
        if not (name.startswith(target + "--") and name.endswith(suffix)):
            continue
        path = os.path.join(where, name)
        try:
            with open(path, "rb") as stream:
                content = stream.read()
        except OSError:
            continue  # written out by another account meanwhile, or busy
        try:
            found.append((path, decode(content)))
        except OSError:
            continue  # something decoding needs is busy: the next read tries again
        except Exception as exc:
            logging.error("[settings] a pending change was unreadable: %s", type(exc).__name__)
            try:
                os.replace(path, path + ".bad")
            except OSError:
                pass
    return found


def forget(path: str) -> None:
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
            # applied again later, which its time allows
            logging.warning("[settings] a written change could not be cleared: %s",
                            type(exc).__name__)
