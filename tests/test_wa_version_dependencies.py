"""core/wa_version_dependencies.py: a newer catalogue brings the dependencies
the install lacks (2026-12-05: wa-version 1.5.5160 asked for semver ^7.8.6,
an install carried 7.8.5, and every check ended "skipped-deps" for a month).

No network: the registry is the injected ``fetch``; node_modules is tmp_path.
"""
import json
import os

import core.wa_version_dependencies as wd
import core.wa_version_refresh as wr
from tests.test_wa_version_refresh import (  # noqa: F401 (fixtures)
    TARBALL, _good_tarball, _installed, _settle_discards, _sri, _stage, _staged, _tgz, tree,
)

SEMVER_TARBALL = "https://registry.npmjs.org/semver/-/semver-7.8.6.tgz"
NEW_DEPS = {"semver": "^7.8.6", "node-fetch": "^2.7.0"}


def _semver_tarball(version="7.8.6", name="semver"):
    return _tgz([
        ("package/package.json", json.dumps({"name": name, "version": version}).encode()),
        ("package/index.js", b"module.exports = {};"),
    ])


def _registry(semver_doc=None, semver_data=None, calls=None, offline=()):
    catalogue = _good_tarball(deps=NEW_DEPS)
    semver_data = semver_data if semver_data is not None else _semver_tarball()
    docs = {
        "https://registry.npmjs.org/@wppconnect/wa-version/latest": {
            "version": "1.5.4964", "dependencies": NEW_DEPS,
            "dist": {"tarball": TARBALL, "integrity": _sri(catalogue)}},
        "https://registry.npmjs.org/semver/latest": semver_doc if semver_doc is not None else {
            "name": "semver", "version": "7.8.6",
            "dist": {"tarball": SEMVER_TARBALL, "integrity": _sri(semver_data)}},
    }

    def fetch(url, max_bytes, deadline=None):
        if calls is not None:
            calls.append(url)
        if any(part in url for part in offline):
            raise OSError("offline")
        if url in docs:
            return json.dumps(docs[url]).encode()
        if url == TARBALL:
            return catalogue
        if url == SEMVER_TARBALL:
            return semver_data
        raise AssertionError(f"unexpected url {url}")
    return fetch


def _nested_semver(root):
    return json.load(open(os.path.join(root, "node_modules", "semver", "package.json")))["version"]


def test_a_dependency_too_old_in_the_install_is_fetched_and_kept_through_the_apply(tree):
    # the tree carries semver 7.8.5 nested in the old copy
    assert _stage(tree, fetch=_registry()) == "staged"
    assert _nested_semver(_staged(tree)) == "7.8.6"
    assert wr.apply_staged(tree.nm, tree.state) == "updated"
    assert _installed(tree) == "1.5.4964"
    # the carried 7.8.5 did not overwrite what the new package asked for
    assert _nested_semver(tree.target) == "7.8.6"


def test_the_apply_still_carries_what_the_stage_did_not_fetch(tree):
    extra = os.path.join(tree.target, "node_modules", "@scope", "kept")
    os.makedirs(extra)
    open(os.path.join(extra, "package.json"), "w").write('{"version": "1.0.0"}')
    assert _stage(tree, fetch=_registry()) == "staged"
    assert wr.apply_staged(tree.nm, tree.state) == "updated"
    assert os.path.isfile(os.path.join(tree.target, "node_modules", "@scope", "kept", "package.json"))


def test_a_carry_cut_short_is_done_again_and_never_installed_half(tree, monkeypatch):
    """A killed process or a full disk halfway through copying semver: the
    second apply used to take the half copy for a module the stage brought,
    and Node then died loading it."""
    old = os.path.join(tree.target, "node_modules", "kept")
    os.makedirs(os.path.join(old, "ranges"))
    for name in ("package.json", "index.js", os.path.join("ranges", "gtr.js")):
        open(os.path.join(old, name), "w").write("{}")
    assert _stage(tree, fetch=_registry()) == "staged"
    real = wd.shutil.copytree

    def killed(source, destination, *args, **kwargs):
        os.makedirs(destination)
        open(os.path.join(destination, "package.json"), "w").write("{}")
        raise OSError("disk full")

    monkeypatch.setattr(wd.shutil, "copytree", killed)
    monkeypatch.setattr(wd, "_remove", lambda path: None)  # a killed process cleans nothing
    assert wr.apply_staged(tree.nm, tree.state) == "error"
    assert not os.path.lexists(os.path.join(_staged(tree), "node_modules", "kept"))
    monkeypatch.undo()
    assert wd.shutil.copytree is real
    assert wr.apply_staged(tree.nm, tree.state) == "updated"
    nested = os.path.join(tree.target, "node_modules")
    assert os.path.isfile(os.path.join(nested, "kept", "ranges", "gtr.js"))
    assert not [name for name in os.listdir(nested) if name.startswith(".carry-")]


def test_the_dependency_arrives_before_the_large_download(tree):
    calls = []
    assert _stage(tree, fetch=_registry(calls=calls)) == "staged"
    assert calls.index(SEMVER_TARBALL) < calls.index(TARBALL)


def test_an_unreachable_dependency_tarball_never_costs_the_large_download(tree):
    calls = []
    assert _stage(tree, fetch=_registry(calls=calls, offline=("semver-7.8.6.tgz",))) == "offline"
    assert TARBALL not in calls


def test_the_dependency_is_planned_before_the_large_download(tree):
    calls = []
    assert _stage(tree, fetch=_registry(semver_doc={"name": "semver", "version": "8.0.0"},
                                        calls=calls)) == "skipped-deps"
    assert TARBALL not in calls


def test_a_registry_version_outside_the_range_is_not_fetched(tree):
    doc = {"name": "semver", "version": "7.8.5",
           "dist": {"tarball": SEMVER_TARBALL, "integrity": _sri(_semver_tarball())}}
    assert _stage(tree, fetch=_registry(semver_doc=doc)) == "skipped-deps"


def test_a_dependency_with_its_own_missing_dependency_is_not_fetched(tree):
    doc = {"name": "semver", "version": "7.8.6", "dependencies": {"lru-cache": "^6.0.0"},
           "dist": {"tarball": SEMVER_TARBALL, "integrity": _sri(_semver_tarball())}}
    assert _stage(tree, fetch=_registry(semver_doc=doc)) == "skipped-deps"


def test_a_tarball_off_the_registry_host_is_rejected(tree):
    doc = {"name": "semver", "version": "7.8.6",
           "dist": {"tarball": "https://example.com/semver.tgz", "integrity": "sha512-x"}}
    assert _stage(tree, fetch=_registry(semver_doc=doc)) == "rejected"


def test_a_tarball_that_does_not_match_its_integrity_is_rejected(tree):
    doc = {"name": "semver", "version": "7.8.6",
           "dist": {"tarball": SEMVER_TARBALL, "integrity": _sri(b"something else")}}
    assert _stage(tree, fetch=_registry(semver_doc=doc)) == "rejected"
    assert not os.path.exists(_staged(tree))


def test_a_tarball_holding_another_package_is_rejected(tree):
    wrong = _semver_tarball(name="not-semver")
    doc = {"name": "semver", "version": "7.8.6",
           "dist": {"tarball": SEMVER_TARBALL, "integrity": _sri(wrong)}}
    assert _stage(tree, fetch=_registry(semver_doc=doc, semver_data=wrong)) == "rejected"


def test_an_unreachable_dependency_is_offline_and_retried(tree):
    assert _stage(tree, fetch=_registry(offline=("semver/latest",))) == "offline"
    assert not os.path.exists(os.path.join(tree.state, "wa_version_refresh.json"))


def test_a_name_that_is_not_an_npm_name_is_never_fetched(tree):
    calls = []
    doc = {"dependencies": {"../evil": "^1.0.0"}}
    assert wd.plan(doc, tree.target, tree.nm, lambda *a, **k: calls.append(a)) == "skipped-deps"
    assert calls == []


def test_dependencies_already_installed_need_nothing(tree):
    doc = {"dependencies": {"semver": "^7.8.5", "node-fetch": "^2.7.0"}}
    assert wd.plan(doc, tree.target, tree.nm, None) == []
