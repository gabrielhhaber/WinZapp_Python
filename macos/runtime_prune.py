"""Drop the WPPConnect server's development packages from the bundled runtime.

client/api is built with its devDependencies (TypeScript, Babel, ESLint,
Jest...), and build_app.py used to ship all of them: about 50,000 files in
node_modules, two thirds of them only ever used to compile src/ into dist/.
Every file costs the user time on every update — Sparkle unpacks and
verifies the whole app, and winzapp_mac/paths_mac.py clones the runtime into
Application Support.

What a Windows end user runs is the reference: ApiSetupDialog installs only
the runtime packages (`npm install --omit=dev`) after
core/api_dependencies.prepare_api_dependencies() has promoted every
devDependency that dist/ imports (@babel/runtime, mongoose, redis...). The
staged copy gets the same manifest, and this keeps exactly what npm would
install for it.

`npm prune --omit=dev` is not used. Measured on the 2.1.0 runtime
(2026-10-15) it trusted the lockfile's stale "dev" flags over the promoted
manifest and deleted @babel/runtime, mongoose, redis, crypto-js and
prom-client — dist/ requires all five. So the closure is computed here from
package-lock.json, the way Node resolves a require(), and every bare import
of dist/ and start.js is then resolved by Node itself: a missing package stops
the build instead of shipping. So does one of compiled code for this Mac that
npm left out: no import names it, the package it belongs to loads it.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
API_DEPENDENCIES = os.path.join(os.path.dirname(HERE), "client", "core", "api_dependencies.py")
# require('pkg') / require("@scope/pkg/sub") with an npm-shaped (lowercase)
# name. dist/ is CommonJS (Babel), so this is every package it loads; the
# lowercase rule skips the page-side require('WAWeb...') calls wa-js evaluates
# inside WhatsApp Web, which are not Node modules.
_REQUIRE = re.compile(r'''\brequire\(\s*["']((?:@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*(?:/[^"'\s]*)?)["']\s*\)''')
# Read by the server at run time but outside dist/: start.js's own requires.
EXTRA_ENTRY_FILES = ("start.js",)
# In the manifest for WinZapp's own use of the binary, not the server's: the
# Mac app always runs the ffmpeg in its lib/ (winzapp_mac/sound_mac.py,
# find_ffmpeg). Left out unless the server's code imports it.
APP_SUPPLIED = {"@ffmpeg-installer/ffmpeg"}
# How many WhatsApp Web documents of @wppconnect/wa-version ship. start.js pins
# the newest it can serve and the package holds two months of them (217 files,
# 195 MB in 1.5.5337); the rest of these are its fallbacks.
# core/wa_version_refresh.py replaces the package with a newer, complete one.
KEPT_WA_BUILDS = 10


def load_api_dependencies():
    """client/core/api_dependencies.py by path: pure standard library, and
    the same promotion ApiSetupDialog applies on Windows."""
    spec = importlib.util.spec_from_file_location("winzapp_api_dependencies", API_DEPENDENCIES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def package_name(spec):
    """'@scope/pkg/sub/path' -> '@scope/pkg', 'pkg/sub' -> 'pkg'."""
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


def _resolve(packages, from_path, name):
    """Where Node finds *name* when required from lockfile path *from_path*:
    its own node_modules, then each enclosing one up to the root."""
    path = from_path
    while True:
        candidate = (path + "/node_modules/" + name) if path else ("node_modules/" + name)
        if candidate in packages:
            return candidate
        if not path:
            return None
        cut = path.rfind("/node_modules/")
        path = path[:cut] if cut >= 0 else ""


def _for_this_mac(entry, arch):
    """Whether npm would install this lockfile entry on a Mac with *arch*
    ("arm64" or "x64"), from its "os" and "cpu" lists."""
    def allowed(values, current):
        if not values:
            return True
        if "!" + current in values:
            return False
        wanted = [v for v in values if not v.startswith("!")]
        return not wanted or current in wanted or "any" in wanted
    return allowed(entry.get("os"), "darwin") and allowed(entry.get("cpu"), arch)


def runtime_closure(lock, roots, arch=None):
    """Lockfile paths reachable from the root package's *roots* through
    dependencies, optionalDependencies and peerDependencies. An optional or
    peer package the lockfile does not hold is simply absent, as in npm.

    With *arch*, an optional package for another platform is not followed.
    npm does not install those, but does install what only they depend on:
    sharp's WebAssembly build, wanted by its FreeBSD and browser packages."""
    packages = lock.get("packages", {})
    keep = set()
    todo = [("", name) for name in roots]
    while todo:
        from_path, name = todo.pop()
        path = _resolve(packages, from_path, name)
        if path is None or path in keep:
            continue
        keep.add(path)
        entry = packages[path]
        if arch and entry.get("optional") and not _for_this_mac(entry, arch):
            keep.discard(path)
            continue
        if entry.get("link") and entry.get("resolved") in packages:
            keep.add(entry["resolved"])
            entry = packages[entry["resolved"]]
        for field in ("dependencies", "optionalDependencies", "peerDependencies"):
            todo.extend((path, dep) for dep in entry.get(field, {}))
    return keep


def removable(lock, keep):
    """Installed lockfile paths outside *keep*, outermost first, never one
    that holds a kept package."""
    out = []
    for path in sorted(lock.get("packages", {}), key=lambda p: (p.count("/node_modules/"), p)):
        if not path.startswith("node_modules/") or path in keep:
            continue
        if any(k.startswith(path + "/") for k in keep):
            continue
        if any(path.startswith(done + "/") for done in out):
            continue
        out.append(path)
    return out


def entry_imports(api_dir):
    """Bare package names imported by dist/ and start.js — what the server
    loads at run time. Babel also compiles upstream's Jest files into dist/;
    they import test tooling and are skipped, as prepare_api_dependencies()
    skips them."""
    names = set()
    files = [os.path.join(api_dir, f) for f in EXTRA_ENTRY_FILES]
    for root, _dirs, filenames in os.walk(os.path.join(api_dir, "dist")):
        if "tests" in os.path.relpath(root, api_dir).split(os.sep):
            continue
        files += [os.path.join(root, f) for f in filenames
                  if f.endswith(".js") and ".test." not in f and ".spec." not in f]
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        for spec in _REQUIRE.findall(text):
            if not spec.startswith("node:"):
                names.add(package_name(spec))
    return names


def _drop_dangling_links(node_modules):
    """.bin entries of removed packages would point nowhere inside the signed app."""
    for root, dirs, files in os.walk(node_modules):
        for name in dirs + files:
            path = os.path.join(root, name)
            if os.path.islink(path) and not os.path.exists(path):
                os.unlink(path)


def unresolved_imports(api_dir, node, names):
    """The names among *names* that Node cannot resolve from api_dir. Its own
    builtin modules are never missing."""
    script = ("const {builtinModules} = require('module');"
              "const names = JSON.parse(process.argv[1]);"
              "const missing = names.filter(n => !builtinModules.includes(n) && (() => {"
              "  try { require.resolve(n + '/package.json', {paths: [process.cwd()]}); return false; }"
              "  catch (e) { try { require.resolve(n, {paths: [process.cwd()]}); return false; }"
              "              catch (e2) { return true; } } })());"
              "process.stdout.write(JSON.stringify(missing));")
    r = subprocess.run([node, "-e", script, json.dumps(sorted(names))], cwd=api_dir,
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def trim_wa_catalogue(api_dir, keep=KEPT_WA_BUILDS):
    """Keep the *keep* newest WhatsApp Web documents of the staged
    @wppconnect/wa-version, in html/ and in versions.json alike. Returns how
    many were removed. Raises when the newest listed build has no document:
    the app would refuse such a package (wa_version_refresh.sanity_check)."""
    package = os.path.join(api_dir, "node_modules", "@wppconnect", "wa-version")
    listing = os.path.join(package, "versions.json")
    html = os.path.join(package, "html")
    with open(listing, encoding="utf-8") as fh:
        catalogue = json.load(fh)

    def build(version):
        return tuple(int(n) for n in version.split("-")[0].split("."))

    listed = sorted((e["version"] for e in catalogue["versions"]), key=build)
    on_disk = {f[:-len(".html")] for f in os.listdir(html) if f.endswith(".html")}
    if not listed or listed[-1] not in on_disk:
        raise ValueError("@wppconnect/wa-version has no document for its newest build")
    kept = set([v for v in listed if v in on_disk][-keep:])
    for version in on_disk - kept:
        os.remove(os.path.join(html, version + ".html"))
    catalogue["versions"] = [e for e in catalogue["versions"] if e["version"] in kept]
    with open(listing, "w", encoding="utf-8") as fh:
        json.dump(catalogue, fh, indent=2)
    return len(on_disk - kept)


def classify_packages(api_dir, arch=None):
    """Two lists of lockfile paths: the packages that the server in *api_dir*
    cannot reach at run time and, with *arch*, those it reaches that are
    compiled for some processors only. Reads the manifest, the lockfile, dist/
    and start.js, not node_modules. None when the manifest has install scripts
    it cannot judge, as prepare_api_dependencies() does: keep everything."""
    flags = load_api_dependencies().prepare_api_dependencies(api_dir, building=False)
    if flags != ["--omit=dev"]:
        print("   (manifest has its own install/build scripts; development packages kept)")
        return None
    with open(os.path.join(api_dir, "package.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    with open(os.path.join(api_dir, "package-lock.json"), encoding="utf-8") as fh:
        lock = json.load(fh)
    roots = set(manifest.get("dependencies", {})) | set(manifest.get("optionalDependencies", {}))
    roots |= set(manifest.get("peerDependencies", {}))
    roots = (roots - APP_SUPPLIED) | entry_imports(api_dir)
    keep = runtime_closure(lock, roots, arch)
    compiled = sorted(path for path in keep if lock["packages"][path].get("cpu")) if arch else []
    return removable(lock, keep), compiled


def copy_node_modules(built_api, api_dir, drop=()):
    """*built_api*/node_modules into *api_dir*, without the *drop* packages:
    they are two thirds of its files, and copying them only to delete them took
    over two minutes of an Intel build."""
    left_out = set(drop)

    def ignore(folder, names):
        base = os.path.relpath(folder, built_api).replace(os.sep, "/")
        return [name for name in names if f"{base}/{name}" in left_out]
    shutil.copytree(os.path.join(built_api, "node_modules"), os.path.join(api_dir, "node_modules"),
                    symlinks=True, ignore=ignore)


def bundle_node_modules(built_api, api_dir, node, arch=None):
    """Give the staged *api_dir* (complete but for node_modules) the packages
    of *built_api* its server can reach at run time. Returns (packages left
    out, what is missing: imports that do not resolve, and compiled packages of
    *arch* that npm did not install): the caller stops the build on any."""
    packages = classify_packages(api_dir, arch)
    if packages is None:
        copy_node_modules(built_api, api_dir)
        return 0, []
    drop, compiled = packages
    copy_node_modules(built_api, api_dir, drop)
    node_modules = os.path.join(api_dir, "node_modules")
    _drop_dangling_links(node_modules)
    # npm's cache of the installed tree; it would still list what was left out.
    hidden = os.path.join(node_modules, ".package-lock.json")
    if os.path.isfile(hidden):
        os.remove(hidden)
    missing = [path for path in compiled if not os.path.isdir(os.path.join(api_dir, path))]
    return len(drop), unresolved_imports(api_dir, node, entry_imports(api_dir)) + missing
