"""Drop the WPPConnect server's development packages from the bundled Linux runtime.

Mirrors macos/runtime_prune.py for Linux (`os: "linux"`, `cpu: "x64" | "arm64"`).
Computes the runtime closure from package-lock.json and verifies every bare
require() in dist/ and start.js still resolves under the bundled Node.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
API_DEPENDENCIES = os.path.join(os.path.dirname(HERE), "client", "core", "api_dependencies.py")
_REQUIRE = re.compile(
    r'''\brequire\(\s*["']((?:@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*(?:/[^"'\s]*)?)["']\s*\)'''
)
EXTRA_ENTRY_FILES = ("start.js",)
APP_SUPPLIED = {"@ffmpeg-installer/ffmpeg"}
KEPT_WA_BUILDS = 10


def load_api_dependencies():
    spec = importlib.util.spec_from_file_location("winzapp_api_dependencies", API_DEPENDENCIES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def package_name(spec):
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


def _resolve(packages, from_path, name):
    path = from_path
    while True:
        candidate = (path + "/node_modules/" + name) if path else ("node_modules/" + name)
        if candidate in packages:
            return candidate
        if not path:
            return None
        cut = path.rfind("/node_modules/")
        path = path[:cut] if cut >= 0 else ""


def _for_this_linux(entry, arch):
    def allowed(values, current):
        if not values:
            return True
        if "!" + current in values:
            return False
        wanted = [v for v in values if not v.startswith("!")]
        return not wanted or current in wanted or "any" in wanted
    return allowed(entry.get("os"), "linux") and allowed(entry.get("cpu"), arch)


def runtime_closure(lock, roots, arch=None):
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
        if arch and entry.get("optional") and not _for_this_linux(entry, arch):
            keep.discard(path)
            continue
        if entry.get("link") and entry.get("resolved") in packages:
            keep.add(entry["resolved"])
            entry = packages[entry["resolved"]]
        for field in ("dependencies", "optionalDependencies", "peerDependencies"):
            todo.extend((path, dep) for dep in entry.get(field, {}))
    return keep


def removable(lock, keep):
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
    for root, dirs, files in os.walk(node_modules):
        for name in dirs + files:
            path = os.path.join(root, name)
            if os.path.islink(path) and not os.path.exists(path):
                os.unlink(path)


def unresolved_imports(api_dir, node, names):
    script = (
        "const {builtinModules} = require('module');"
        "const names = JSON.parse(process.argv[1]);"
        "const missing = names.filter(n => !builtinModules.includes(n) && (() => {"
        "  try { require.resolve(n + '/package.json', {paths: [process.cwd()]}); return false; }"
        "  catch (e) { try { require.resolve(n, {paths: [process.cwd()]}); return false; }"
        "              catch (e2) { return true; } } })());"
        "process.stdout.write(JSON.stringify(missing));"
    )
    r = subprocess.run([node, "-e", script, json.dumps(sorted(names))], cwd=api_dir,
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def trim_wa_catalogue(api_dir, keep=KEPT_WA_BUILDS):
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


def prune_dev_modules(api_dir, node, arch=None):
    flags = load_api_dependencies().prepare_api_dependencies(api_dir, building=False)
    if flags != ["--omit=dev"]:
        print("   (manifest has its own install/build scripts; development packages kept)")
        return 0, []
    with open(os.path.join(api_dir, "package.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    with open(os.path.join(api_dir, "package-lock.json"), encoding="utf-8") as fh:
        lock = json.load(fh)
    roots = set(manifest.get("dependencies", {})) | set(manifest.get("optionalDependencies", {}))
    roots |= set(manifest.get("peerDependencies", {}))
    roots = (roots - APP_SUPPLIED) | entry_imports(api_dir)
    keep = runtime_closure(lock, roots, arch)
    drop = removable(lock, keep)
    for path in drop:
        full = os.path.join(api_dir, *path.split("/"))
        if os.path.islink(full):
            os.unlink(full)
        elif os.path.isdir(full):
            shutil.rmtree(full)
    node_modules = os.path.join(api_dir, "node_modules")
    _drop_dangling_links(node_modules)
    hidden = os.path.join(node_modules, ".package-lock.json")
    if os.path.isfile(hidden):
        os.remove(hidden)
    return len(drop), unresolved_imports(api_dir, node, entry_imports(api_dir))
