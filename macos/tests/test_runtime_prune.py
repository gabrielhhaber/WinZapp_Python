"""Leaving the server's development packages out of the bundled runtime
(macos/runtime_prune.py).

The measured trap this guards: `npm prune --omit=dev` on the 2.1.0 runtime
trusted the lockfile's "dev" flags and deleted @babel/runtime, mongoose,
redis, crypto-js and prom-client, all required by dist/. Here a lockfile
says exactly that, and the package dist/ requires must survive.
"""

import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "macos")]

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS build")

import runtime_prune  # noqa: E402
import server_runtime  # noqa: E402

NODE = shutil.which("node")


def _write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def _package(api, path, deps=None):
    _write(os.path.join(api, *path.split("/"), "package.json"),
           json.dumps({"name": path.rsplit("node_modules/", 1)[-1], "version": "1.0.0",
                       "main": "index.js", "dependencies": deps or {}}))
    _write(os.path.join(api, *path.split("/"), "index.js"), "module.exports = 1;")


def _api(tmp_path):
    """express (runtime) -> body-parser; @babel/runtime is a devDependency
    the lockfile flags dev though dist/ requires it; eslint is dev only and
    holds a nested copy of body-parser; jest is required by dist/tests only."""
    api = str(tmp_path / "api")
    lock = {"": {"dependencies": {"express": "^4"},
                 "devDependencies": {"@babel/runtime": "^7", "eslint": "^9", "jest": "^29"}},
            "node_modules/express": {"dependencies": {"body-parser": "^1"}},
            "node_modules/body-parser": {},
            "node_modules/@babel/runtime": {"dev": True},
            "node_modules/eslint": {"dev": True, "dependencies": {"body-parser": "^2"}},
            "node_modules/eslint/node_modules/body-parser": {"dev": True},
            "node_modules/jest": {"dev": True}}
    for path, entry in lock.items():
        if path:
            _package(api, path, entry.get("dependencies"))
    _write(os.path.join(api, "package.json"), json.dumps(
        {"name": "api", "version": "2.8.0", "dependencies": {"express": "^4"},
         "devDependencies": {"@babel/runtime": "^7", "eslint": "^9", "jest": "^29"},
         "scripts": {"prepare": "husky install"}}))
    _write(os.path.join(api, "package-lock.json"), json.dumps({"lockfileVersion": 3, "packages": lock}))
    _write(os.path.join(api, "dist", "server.js"),
           "var _x = require(\"@babel/runtime/helpers/interopRequireDefault\");\n"
           "var e = require('express');\n"
           "page.evaluate(() => window.require('WAWebMobilePlatforms'));\n"
           "var p = require('path'); var f = require('node:fs'); var r = require('./util');\n")
    _write(os.path.join(api, "dist", "tests", "server.test.js"), "require('jest');")
    _write(os.path.join(api, "start.js"), "require('express');")
    os.makedirs(os.path.join(api, "node_modules", ".bin"))
    os.symlink("../eslint/index.js", os.path.join(api, "node_modules", ".bin", "eslint"))
    os.symlink("../express/index.js", os.path.join(api, "node_modules", ".bin", "express"))
    _write(os.path.join(api, "node_modules", ".package-lock.json"), "{}")
    return api


def test_entry_imports_are_the_servers_node_packages(tmp_path):
    assert runtime_prune.entry_imports(_api(tmp_path)) == {"@babel/runtime", "express", "path"}


def test_nested_copies_resolve_the_way_node_does():
    lock = {"packages": {"": {}, "node_modules/a": {"dependencies": {"b": "2"}},
                         "node_modules/a/node_modules/b": {"dependencies": {"c": "1"}},
                         "node_modules/b": {}, "node_modules/c": {},
                         "node_modules/d": {"peerDependencies": {"missing": "1"},
                                            "optionalDependencies": {"gone": "1"}}}}
    keep = runtime_prune.runtime_closure(lock, {"a", "d"})
    assert keep == {"node_modules/a", "node_modules/a/node_modules/b", "node_modules/c",
                    "node_modules/d"}
    assert runtime_prune.removable(lock, keep) == ["node_modules/b"]


def test_a_kept_package_is_never_inside_a_removed_one():
    lock = {"packages": {"node_modules/x": {}, "node_modules/x/node_modules/y": {}}}
    assert runtime_prune.removable(lock, {"node_modules/x/node_modules/y"}) == []
    assert runtime_prune.removable(lock, set()) == ["node_modules/x"]


def _staged(built, tmp_path):
    """What build_app.py has in the app when node_modules is still to come."""
    api = str(tmp_path / "staged")
    shutil.copytree(built, api, ignore=lambda folder, names: ["node_modules"] if folder == built else [])
    return api


@pytest.mark.skipif(not NODE, reason="needs node")
def test_dev_packages_stay_out_and_what_dist_requires_comes(tmp_path):
    built = _api(tmp_path)
    api = _staged(built, tmp_path)
    left_out, missing = runtime_prune.bundle_node_modules(built, api, NODE)
    nm = os.path.join(api, "node_modules")
    assert missing == []
    assert left_out == 2
    for kept in ("express", "body-parser", os.path.join("@babel", "runtime")):
        assert os.path.isfile(os.path.join(nm, kept, "index.js")), kept
    assert not os.path.exists(os.path.join(nm, "eslint"))
    assert not os.path.exists(os.path.join(nm, "jest"))
    assert sorted(os.listdir(os.path.join(nm, ".bin"))) == ["express"]
    assert not os.path.exists(os.path.join(nm, ".package-lock.json"))
    # The same manifest an end user's npm install gets on Windows.
    manifest = json.load(open(os.path.join(api, "package.json")))
    assert "@babel/runtime" in manifest["dependencies"]
    assert "prepare" not in manifest["scripts"]
    # client/api keeps everything for the next build.
    assert os.path.isdir(os.path.join(built, "node_modules", "eslint"))
    assert "prepare" in json.load(open(os.path.join(built, "package.json")))["scripts"]


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_package_dist_needs_but_nobody_installed_is_reported(tmp_path):
    built = _api(tmp_path)
    shutil.rmtree(os.path.join(built, "node_modules", "express"))
    _, missing = runtime_prune.bundle_node_modules(built, _staged(built, tmp_path), NODE)
    assert missing == ["express"]


def test_unknown_install_scripts_keep_everything(tmp_path):
    built = _api(tmp_path)
    manifest = json.load(open(os.path.join(built, "package.json")))
    manifest["scripts"]["postinstall"] = "node fetch-things.js"
    _write(os.path.join(built, "package.json"), json.dumps(manifest))
    api = _staged(built, tmp_path)
    assert runtime_prune.bundle_node_modules(built, api, NODE or "node") == (0, [])
    assert os.path.isdir(os.path.join(api, "node_modules", "eslint"))


@pytest.mark.parametrize("missing, stopped_by", [(["mongoose"], "mongoose"), ([], "sharp does not load")])
def test_the_build_stops_when_the_pruned_runtime_cannot_load(tmp_path, monkeypatch, missing, stopped_by):
    node_dir, client, runtime = tmp_path / "node", tmp_path / "client", tmp_path / "runtime"
    _write(str(node_dir / "bin" / "node"), "#!node")
    os.makedirs(node_dir / "lib" / "node_modules" / "npm")
    _write(str(client / "api" / "start.js"))
    asked = []

    def load(destination):
        assert destination == str(runtime)
        sys.exit("sharp does not load")
    monkeypatch.setattr(server_runtime, "CLIENT", str(client))
    monkeypatch.setattr(server_runtime, "check_it_loads", load)
    monkeypatch.setattr(runtime_prune, "bundle_node_modules",
                        lambda built, api, node, arch: asked.append(node) or (3, missing))
    with pytest.raises(SystemExit, match=stopped_by):
        server_runtime.stage(str(node_dir), str(runtime))
    assert asked == [str(runtime / "node" / "node")]        # the file check_it_loads() starts too


def test_build_app_loads_by_path_without_its_directory_on_sys_path(monkeypatch):
    """appcast.py's sign_update_tool() loads build_app.py by file path, where
    the script's own directory is not on sys.path: its imports from there must
    still resolve."""
    import importlib.util
    import os
    import sys

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    monkeypatch.setattr(sys, "path", [p for p in sys.path if os.path.abspath(p or ".") != here])
    for name in ("bridge_bundle", "server_runtime", "runtime_prune"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    spec = importlib.util.spec_from_file_location("build_app_by_path", os.path.join(here, "build_app.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.bridge_bundle.__file__.startswith(here)
    assert sys.modules["server_runtime"].__file__.startswith(here)


def test_a_package_only_other_platforms_want_is_not_kept():
    """sharp's WebAssembly build has no os/cpu of its own, so npm installs it."""
    lock = {"packages": {
        "": {},
        "node_modules/sharp": {"optionalDependencies": {
            "@img/sharp-darwin-arm64": "1", "@img/sharp-darwin-x64": "1",
            "@img/sharp-freebsd-wasm32": "1", "@img/sharp-webcontainers-wasm32": "1"}},
        "node_modules/@img/sharp-darwin-arm64": {"optional": True, "os": ["darwin"], "cpu": ["arm64"]},
        "node_modules/@img/sharp-darwin-x64": {"optional": True, "os": ["darwin"], "cpu": ["x64"]},
        "node_modules/@img/sharp-freebsd-wasm32": {
            "optional": True, "os": ["freebsd"], "dependencies": {"@img/sharp-wasm32": "1"}},
        "node_modules/@img/sharp-webcontainers-wasm32": {
            "optional": True, "cpu": ["wasm32"], "dependencies": {"@img/sharp-wasm32": "1"}},
        "node_modules/@img/sharp-wasm32": {"optional": True},
    }}
    assert runtime_prune.runtime_closure(lock, ["sharp"], "arm64") == {
        "node_modules/sharp", "node_modules/@img/sharp-darwin-arm64"}
    assert runtime_prune.runtime_closure(lock, ["sharp"], "x64") == {
        "node_modules/sharp", "node_modules/@img/sharp-darwin-x64"}


@pytest.mark.skipif(not NODE, reason="needs Node")
@pytest.mark.parametrize("installed", [True, False])
def test_the_apps_node_loads_the_compiled_packages_it_gets(tmp_path, installed):
    """An Apple Silicon Node installs the Intel app's packages, and nothing imports sharp's
    own library by name: without it the app would ship a server that does not start."""
    api = str(tmp_path / "api")
    (tmp_path / "node").mkdir()
    os.symlink(NODE, tmp_path / "node" / "node")
    for name in server_runtime.COMPILED:
        _package(api, f"node_modules/{name}")
    _write(os.path.join(api, "node_modules", "sharp", "index.js"), "require('@img/sharp-darwin-x64');")
    if installed:
        _package(api, "node_modules/@img/sharp-darwin-x64")
        server_runtime.check_it_loads(str(tmp_path))
    else:
        with pytest.raises(SystemExit, match="@img/sharp-darwin-x64"):
            server_runtime.check_it_loads(str(tmp_path))


@pytest.mark.skipif(not NODE, reason="needs Node")
@pytest.mark.parametrize("imported", [False, True])
def test_the_servers_ffmpeg_is_left_out_unless_the_server_imports_it(tmp_path, imported):
    built = _api(tmp_path)
    for name in ("package.json", "package-lock.json"):
        path = os.path.join(built, name)
        with open(path) as fh:
            data = json.load(fh)
        if name == "package.json":
            data["dependencies"]["@ffmpeg-installer/ffmpeg"] = "^1"
        else:
            data["packages"]["node_modules/@ffmpeg-installer/ffmpeg"] = {}
        _write(path, json.dumps(data))
    _package(built, "node_modules/@ffmpeg-installer/ffmpeg")
    if imported:
        _write(os.path.join(built, "dist", "media.js"), "require('@ffmpeg-installer/ffmpeg');")
    api = _staged(built, tmp_path)
    _, missing = runtime_prune.bundle_node_modules(built, api, NODE, "arm64")
    assert missing == []
    assert os.path.isdir(os.path.join(api, "node_modules", "@ffmpeg-installer", "ffmpeg")) is imported


def _catalogue(tmp_path, versions, documents=None):
    package = os.path.join(str(tmp_path), "node_modules", "@wppconnect", "wa-version")
    _write(os.path.join(package, "versions.json"), json.dumps(
        {"currentVersion": versions[-1], "versions": [{"version": v, "expire": "x"} for v in versions]}))
    for version in versions if documents is None else documents:
        _write(os.path.join(package, "html", version + ".html"), "<html>")
    return package


def test_only_the_newest_whatsapp_documents_ship(tmp_path):
    # 999 is older than 1000: builds are ordered as numbers, not as text.
    versions = [f"2.3000.{n}-alpha" for n in (999, 1000, 1001, 1002)]
    package = _catalogue(tmp_path, versions)
    assert runtime_prune.trim_wa_catalogue(str(tmp_path), keep=2) == 2
    assert sorted(os.listdir(os.path.join(package, "html"))) == [v + ".html" for v in versions[2:]]
    with open(os.path.join(package, "versions.json")) as fh:
        catalogue = json.load(fh)
    assert [e["version"] for e in catalogue["versions"]] == versions[2:]
    assert catalogue["currentVersion"] == versions[-1]


def test_a_catalogue_without_its_newest_document_stops_the_build(tmp_path):
    versions = ["2.3000.1-alpha", "2.3000.2-alpha"]
    _catalogue(tmp_path, versions, documents=versions[:1])
    with pytest.raises(ValueError):
        runtime_prune.trim_wa_catalogue(str(tmp_path))
