#!/usr/bin/env python3
"""The WPPConnect server the app carries: Contents/Resources/runtime/{api,node,STAMP}.

    python3 macos/server_runtime.py <node folder> <destination> [--no-build]

setup_api.py builds client/api with that Node (--no-build: the one already there is
taken), and what the app needs of it goes to <destination>, without the server's
development packages (runtime_prune.py). build_app.py runs this in a child process
beside the app's own steps, which read nothing of it.
"""

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:        # loaded by path (build_app.py explains)
    sys.path.insert(0, HERE)

import runtime_prune     # noqa: E402

ROOT = os.path.dirname(HERE)
CLIENT = os.path.join(ROOT, "client")
NODE_ARCH = {"arm64": "arm64", "x86_64": "x64"}.get(platform.machine())

# api/ entries the server writes at run time, or that a runtime never needs
# (upstream's git hooks and editor settings included).
API_SKIP = {"log", "uploads", "WhatsAppImages", "wppconnect_tokens", "tokens", "userDataDir",
            "src", "docs", ".git", ".github", ".husky", ".vscode"}


def node_version():
    with open(os.path.join(CLIENT, "node_download_config.py")) as fh:
        return re.search(r'NODE_VERSION\s*=\s*"([^"]+)"', fh.read()).group(1)


def build(node_dir):
    """client/api. Exits when it was not made: the app must not ship an older or
    half-made one."""
    env = dict(os.environ, PATH=os.path.join(node_dir, "bin") + os.pathsep + os.environ["PATH"])
    code = subprocess.run([sys.executable, "-u", os.path.join(ROOT, "setup_api.py")], env=env,
                          cwd=ROOT).returncode
    if code != 0:
        sys.exit(f"setup_api.py failed (exit {code})")
    if not os.path.isdir(os.path.join(CLIENT, "api", "dist")):
        sys.exit("setup_api.py did not produce client/api/dist")


def stage(node_dir, destination):
    """Copies the runtime to *destination*, replacing what is there."""
    if os.path.exists(destination):
        shutil.rmtree(destination)
    os.makedirs(os.path.join(destination, "node"))
    shutil.copy2(os.path.join(node_dir, "bin", "node"), os.path.join(destination, "node", "node"))
    shutil.copytree(os.path.join(node_dir, "lib", "node_modules"),
                    os.path.join(destination, "node", "node_modules"), symlinks=True)
    api_src = os.path.join(CLIENT, "api")
    os.makedirs(os.path.join(destination, "api"))
    for name in os.listdir(api_src):
        if name in API_SKIP or name == "node_modules":
            continue
        src, dst = os.path.join(api_src, name), os.path.join(destination, "api", name)
        if os.path.isdir(src) and not os.path.islink(src):
            subprocess.run(["ditto", src, dst], check=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
    # Development packages stay out of the copy only: client/api keeps them for
    # the next build (runtime_prune.py).
    left_out, missing = runtime_prune.bundle_node_modules(
        api_src, os.path.join(destination, "api"), os.path.join(node_dir, "bin", "node"), NODE_ARCH)
    if missing:
        sys.exit(f"the pruned runtime cannot load: {', '.join(missing)}")
    print(f"   {left_out} packages left out", flush=True)
    trimmed = runtime_prune.trim_wa_catalogue(os.path.join(destination, "api"))
    print(f"   {trimmed} older WhatsApp Web documents left out", flush=True)
    # Identifies this runtime: the app reinstalls it into Application Support
    # whenever the stamp differs (winzapp_mac/paths_mac.py).
    h = hashlib.sha256()
    h.update(node_version().encode())
    for rel in ("package-lock.json", "package.json", os.path.join("dist", "config.js")):
        path = os.path.join(api_src, rel)
        if os.path.isfile(path):
            h.update(open(path, "rb").read())
    head = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    h.update(head.encode())
    with open(os.path.join(destination, "STAMP"), "w") as fh:
        fh.write(f"{head[:12]}-{h.hexdigest()[:16]}\n")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("node_dir")
    parser.add_argument("destination")
    parser.add_argument("--no-build", action="store_true", help="take client/api as it is")
    a = parser.parse_args(argv)
    # The log of a child process has no times of its own.
    began = time.monotonic()
    if not a.no_build:
        build(a.node_dir)
    built = time.monotonic()
    stage(a.node_dir, a.destination)
    print(f"   client/api: {built - began:.0f} s, its copy for the app: {time.monotonic() - built:.0f} s",
          flush=True)


if __name__ == "__main__":
    main()
