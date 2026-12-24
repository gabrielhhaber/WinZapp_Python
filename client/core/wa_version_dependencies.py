"""The runtime dependencies a newer wa-version catalogue needs and the install
does not have.

A registry tarball never ships node_modules, so a staged catalogue used to
borrow the old copy's nested modules and the shared ones. When a release
raised a dependency's floor past what an install had (wa-version 1.5.5160
asked for semver ^7.8.6; an install carried 7.8.5), every check ended
"skipped-deps" for good: the catalogue froze, the pinned WhatsApp Web build
fell a month behind, and WhatsApp's live VoIP modules stopped loading on the
old page (docs/traps/whatsapp-web-version-pin.md, 2026-12-05).

So the stage brings them itself, under the same rules as the catalogue:
``/<name>/latest`` from the registry only, inside the declared range, its own
dependencies already installed (no graph is resolved here), a tarball on the
registry's host matching its integrity, extracted by ``safe_extract`` into
the staged package's own node_modules. Anything else keeps "skipped-deps".
The apply then lets the old copy fill in only what the staged package lacks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tarfile

from core import wa_version_refresh as wr
from core.wa_version_lifecycle import filesystem_path

#: npm package names: lower case, an optional @scope/, no path tricks.
_NAME = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")
#: semver measured 30 KB packed (7.8.6); the cap leaves room, not a runaway.
MAX_DEPENDENCY_TARBALL_BYTES = 5 * 1024 * 1024


def plan(doc, target: str, node_modules: str, fetch):
    """[(name, version, dist)] for every dependency of ``doc`` the install lacks
    and the registry can supply, or an outcome string: "skipped-deps" when one
    cannot be supplied, "offline" when the registry did not answer, "rejected"
    when its document points outside the registry."""
    deps = doc.get("dependencies") or {}
    if not isinstance(deps, dict):
        return "skipped-deps"
    needed = []
    for name, spec in deps.items():
        if wr.dependencies_satisfied({"dependencies": {name: spec}}, target, node_modules):
            continue
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            return "skipped-deps"
        try:
            found = json.loads(fetch(f"https://{wr.REGISTRY_HOST}/{name}/latest",
                                     wr.MAX_VERSION_DOC_BYTES, wr.LATEST_DEADLINE_SECONDS))
        except (OSError, ValueError):
            return "offline"
        if not isinstance(found, dict) or found.get("name") != name:
            return "skipped-deps"
        version = found.get("version")
        # An unreadable range (None) is never a match.
        if wr.satisfies_range(version, spec) is not True:
            return "skipped-deps"
        if not wr.dependencies_satisfied(found, target, node_modules):
            return "skipped-deps"
        dist = found.get("dist")
        if not isinstance(dist, dict) or not wr.tarball_url_allowed(dist.get("tarball")):
            return "rejected"
        needed.append((name, version, dist))
    return needed


def download(needed, fetch):
    """[(name, version, verified tarball)] for each planned dependency, or the
    outcome string that stopped it. Nothing touches the disk yet, so a caller
    can ask for these few KB before the 43 MB catalogue."""
    packages = []
    for name, version, dist in needed:
        try:
            data = fetch(dist["tarball"], MAX_DEPENDENCY_TARBALL_BYTES,
                         wr.TARBALL_DEADLINE_SECONDS)
        except (OSError, ValueError):
            return "offline"
        if not wr.verify_integrity(data, dist.get("integrity"), dist.get("shasum")):
            return "rejected"
        packages.append((name, version, data))
    return packages


def extract_into(packages, package_dir: str):
    """Extract what ``download`` returned into ``package_dir``/node_modules;
    None when all landed, else the outcome."""
    for name, version, data in packages:
        destination = os.path.join(package_dir, "node_modules", *name.split("/"))
        try:
            wr.safe_extract(data, destination)
        except (wr.UnsafeArchive, tarfile.TarError, OSError, EOFError, ValueError):
            return "rejected"
        landed = wr._read_json(os.path.join(destination, "package.json"))
        if not isinstance(landed, dict) or landed.get("name") != name or landed.get("version") != version:
            return "rejected"
    return None


def carry_missing(old_nested: str, new_nested: str) -> None:
    """Copy the old copy's nested modules the staged package does not have.

    What the stage fetched stays: it is the version the new package asked for,
    and the old one may be exactly the copy that was too old. Scoped packages
    are merged one level down, so an @scope/ folder can hold both.
    """
    old_nested, new_nested = filesystem_path(old_nested), filesystem_path(new_nested)
    os.makedirs(new_nested, exist_ok=True)
    for entry in os.listdir(old_nested):
        source, destination = os.path.join(old_nested, entry), os.path.join(new_nested, entry)
        if entry.startswith("@") and os.path.isdir(source):
            os.makedirs(destination, exist_ok=True)
            for inner in os.listdir(source):
                _copy_absent(os.path.join(source, inner), os.path.join(destination, inner))
        else:
            _copy_absent(source, destination)


def _copy_absent(source: str, destination: str) -> None:
    """Whole or not at all: a copy cut short (a full disk, a killed process)
    must not sit under the final name, where the next apply would take it for
    a module the stage brought and install it broken. The temporary name is
    fixed, so that next apply (alone, under its lock) finds and replaces it."""
    if os.path.lexists(destination):
        return
    folder, name = os.path.split(destination)
    partial = os.path.join(folder, f".carry-{name}")
    _remove(partial)
    try:
        if os.path.isdir(source):
            shutil.copytree(source, partial)
        else:
            shutil.copy2(source, partial)
        os.rename(partial, destination)
    except BaseException:
        _remove(partial)
        raise


def _remove(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        os.remove(path)
