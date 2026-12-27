"""What WinZapp left in the temporary folder: reviewed, confirmed, then removed.

Nothing here decides what is a leftover: the update sweep (update_temp_sweep)
and the temporary-file sweep (core/transcription/temp_sweep) already name what
WinZapp made, how long it waits for it and what it never touches (a package an
installer owns, a copy the clipboard still holds). `collect` asks them and
records, for every item, its identity and the exact files inside it. That
record is the confirmed set: `execute` removes nothing outside it, so a file
made after the review is never deleted, and it asks the sweeps' own question
again for each item right before it is removed. A walk never follows links and
no file is opened. Whatever the review could not cover (too many items, a
folder too large to list) is counted as unreviewed and is left alone.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
import stat
import tempfile
import time

from . import safe_remove
from .identity_support import RELIABLE, identity_support
from .types import unsafe

#: A folder listed in more nodes than this is not reviewed (and so not removed).
MAX_NODES_PER_ENTRY = 20000
#: Memory bound of one review: items and listed nodes, over all items.
MAX_ENTRIES = 20000
MAX_TOTAL_NODES = 200000
#: While a folder is emptied, whether an installer or the clipboard now holds it
#: is asked again every this many files.
RECHECK_EVERY = 50     # installer lease (opens a file); the clipboard is asked for every file


@dataclass(frozen=True)
class Item:
    kind: str                 # "update" or "temporary"
    path: str
    ident: tuple              # (device, inode) at the review
    is_dir: bool
    size: int                 # bytes of the file, or of the files listed
    mtime_ns: int = 0         # of a file
    files: tuple = ()         # ((relative path, size, mtime_ns, inode), ...) of a folder
    dirs: tuple = ()          # ((relative path, (device, inode)), ...) deepest first


@dataclass(frozen=True)
class Report:
    updates: int
    update_bytes: int
    temporaries: int
    temporary_bytes: int
    complete: bool
    cancelled: bool = False
    unreviewed: int = 0
    items: tuple = ()
    blocked: bool = False     # the folder's file system cannot prove a file's identity

    @property
    def count(self):
        return self.updates + self.temporaries

    @property
    def total_bytes(self):
        return self.update_bytes + self.temporary_bytes


@dataclass(frozen=True)
class Outcome:
    removed: int = 0          # items gone completely
    skipped: int = 0          # items kept or only partly removed, with the reason checked at that moment
    remaining: int = 0        # items not looked at because of Stop
    freed: int = 0            # bytes of the files actually removed
    cancelled: bool = False


def review_entry(path, kind, cancel=lambda: False, limit=MAX_NODES_PER_ENTRY):
    """(Item or None, nodes). None: not reviewable (a link, vanished, too large,
    Stop); the entry is then counted as unreviewed and never removed."""
    try:
        info = os.lstat(path)
    except OSError:
        return None, 0
    if unsafe(info) or not info.st_ino:
        return None, 0                  # no file index: identity cannot be confirmed
    ident = (info.st_dev, info.st_ino)
    if not stat.S_ISDIR(info.st_mode):
        return Item(kind, path, ident, False, info.st_size, info.st_mtime_ns), 1
    files, dirs, size, nodes, pending = [], [], 0, 0, [(path, "")]
    while pending:
        folder, relative = pending.pop()
        try:
            with os.scandir(folder) as children:
                for child in children:
                    nodes += 1
                    if nodes > limit or cancel():
                        return None, nodes
                    try:
                        # lstat, not DirEntry.stat: on Windows the latter has no inode.
                        child_info = os.lstat(child.path)
                    except OSError:
                        continue
                    if unsafe(child_info):
                        continue                    # a link is never listed, so never removed
                    if not child_info.st_ino:
                        return None, nodes          # identity cannot be confirmed here
                    name = os.path.join(relative, child.name)
                    if stat.S_ISDIR(child_info.st_mode):
                        dirs.append((name, (child_info.st_dev, child_info.st_ino)))
                        pending.append((child.path, name))
                    else:
                        files.append((name, child_info.st_size, child_info.st_mtime_ns,
                                      child_info.st_ino))
                        size += child_info.st_size
        except OSError:
            return None, nodes
    dirs.sort(key=lambda entry: entry[0].count(os.sep), reverse=True)
    return Item(kind, path, ident, True, size, 0, tuple(files), tuple(dirs)), nodes + 1


def collect(cancel=lambda: False, temp_dir=None, now=None, clipboard_paths=None,
            update_finder=None, temporary_finder=None):
    """Review what the two sweeps would remove now; the result is the set a
    confirmation covers."""
    if update_finder is None:
        from update_temp_sweep import stale_update_temporaries as update_finder
    if temporary_finder is None:
        from core.transcription.temp_sweep import stale_temporaries as temporary_finder
    root = temp_dir or tempfile.gettempdir()
    if identity_support(root) != RELIABLE:
        # FAT, exFAT, a share or an unrecognised system: no id is a proof, so no item.
        return Report(0, 0, 0, 0, True, blocked=True)
    items, unreviewed, nodes_left = [], 0, MAX_TOTAL_NODES
    for kind, finder, extra in (
            ("update", update_finder, {}),
            ("temporary", temporary_finder, {"clipboard_paths": clipboard_paths})):
        for path in finder(root, now, **extra):
            if cancel():
                return _report(items, unreviewed, True)
            if len(items) >= MAX_ENTRIES or nodes_left <= 0:
                unreviewed += 1
                continue
            item, nodes = review_entry(path, kind, cancel, min(MAX_NODES_PER_ENTRY, nodes_left))
            nodes_left -= nodes
            if item is None:
                if cancel():
                    return _report(items, unreviewed, True)
                unreviewed += 1
            else:
                items.append(item)
    return _report(items, unreviewed, False)


def _report(items, unreviewed, cancelled):
    totals = {"update": [0, 0], "temporary": [0, 0]}
    for item in items:
        totals[item.kind][0] += 1
        totals[item.kind][1] += item.size
    return Report(totals["update"][0], totals["update"][1], totals["temporary"][0],
                  totals["temporary"][1], not unreviewed and not cancelled, cancelled,
                  unreviewed, tuple(items))


def _same(path, ident, is_dir):
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if (unsafe(info) or (info.st_dev, info.st_ino) != ident
            or stat.S_ISDIR(info.st_mode) != is_dir):
        return None
    return info


def _still_leftover(item, now, clipboard_paths):
    if item.kind == "update":
        from update_temp_sweep import is_stale_update
        return is_stale_update(item.path, now)
    from core.transcription.temp_sweep import is_stale_temporary
    return is_stale_temporary(item.path, now, clipboard_paths=clipboard_paths)


def _now_held(item, clipboard_paths):
    """Whether, in the middle of emptying a folder, an installer or the
    clipboard has started to hold it. (The age rule is not asked again here: our
    own deletions move the folder's time.)"""
    name = os.path.basename(item.path)
    if item.kind == "update":
        from update_temp_sweep import package_busy
        return name.startswith(_extract_prefix()) and package_busy(item.path)
    from core import clipboard_files
    from core.transcription.temp_sweep import COPY_PREFIXES
    if not name.startswith(COPY_PREFIXES):
        return False
    held = clipboard_paths() if callable(clipboard_paths) else clipboard_paths
    return held is None or clipboard_files.names_inside(item.path, held)


def _extract_prefix():
    from update_package import EXTRACT_PREFIX
    return EXTRACT_PREFIX


# execute() trusts the report: only collect() checks the file system's identity support.
def execute(items, cancel=lambda: False, clipboard_paths=None, now=None,
            remove_file=None, remove_dir=os.rmdir):
    """Remove the confirmed items and nothing else.

    Each item is looked at again right before it goes: same identity, still
    the same size and time, and the sweeps' own rule (age, installer lease,
    clipboard) still says it may go. A folder loses only the files and folders
    recorded at the review, and only those unchanged since; anything new in it
    stays, so the folder then stays too. `clipboard_paths` is called for a
    copy folder at that moment. Stop ends the work before the next file."""
    removed = skipped = freed = 0
    total = len(items)

    def delete(path, inode, size, mtime_ns):
        """True when this file, verified as the reviewed one, is gone."""
        if remove_file is None:
            return safe_remove.remove_file(path, inode, size, mtime_ns)
        try:                                   # a stand-in for tests: look, then remove
            current = os.lstat(path)
            if (unsafe(current) or current.st_size != size or current.st_mtime_ns != mtime_ns
                    or current.st_ino != inode):
                return False
            remove_file(path)
        except OSError:
            return False
        return True
    for position, item in enumerate(items):
        if cancel():
            return Outcome(removed, skipped, total - position, freed, True)
        info = _same(item.path, item.ident, item.is_dir)
        if info is None or not _still_leftover(
                item, time.time() if now is None else now, clipboard_paths):
            skipped += 1
            continue
        if not item.is_dir:
            if delete(item.path, item.ident[1], item.size, item.mtime_ns):
                removed += 1
                freed += item.size
            else:
                skipped += 1
            continue
        whole = True
        # A folder of the manifest replaced since the review (a junction, say)
        # makes everything under it unreachable for this removal.
        gone = set()
        # The clipboard has a cheap change counter, so it is asked before every
        # file; the installer lease costs an open, so every few files.
        every = 1 if item.kind == "temporary" else RECHECK_EVERY
        for relative, ident in item.dirs:
            if cancel():
                return Outcome(removed, skipped + 1, total - position - 1, freed, True)
            if _same(os.path.join(item.path, relative), ident, True) is None:
                gone.add(relative)
        for number, (relative, size, mtime_ns, inode) in enumerate(item.files):
            if cancel():
                return Outcome(removed, skipped + 1, total - position - 1, freed, True)
            if number % every == 0 and _now_held(item, clipboard_paths):
                whole = False
                break
            parent = os.path.dirname(relative)
            blocked = False
            while parent:
                if parent in gone:
                    blocked = True
                    break
                parent = os.path.dirname(parent)
            if blocked:
                whole = False
                continue
            path = os.path.join(item.path, relative)
            if delete(path, inode, size, mtime_ns):
                freed += size
            elif os.path.lexists(path):
                whole = False                  # changed, replaced or in use: left alone
        for relative, _ident in item.dirs + (("", item.ident),):
            if cancel():
                return Outcome(removed, skipped + 1, total - position - 1, freed, True)
            if relative in gone:
                whole = False
                continue
            try:
                path = os.path.join(item.path, relative) if relative else item.path
                if not unsafe(os.lstat(path)):
                    remove_dir(path)
            except FileNotFoundError:
                continue
            except OSError:
                whole = False
        if whole:
            removed += 1
        else:
            skipped += 1
    return Outcome(removed, skipped, 0, freed, False)
