#!/usr/bin/env python3
"""The WPPConnect server the app carries: Contents/Resources/runtime/{api,node,STAMP}.

    python3 macos/server_runtime.py <node folder> <destination> [--build-with <node folder>] [--no-build]

setup_api.py builds client/api (--no-build: the one already there is taken), and what
the app needs of it goes to <destination>, without the server's development packages
(runtime_prune.py). The app gets the first Node. It also does the work, unless
--build-with names one for the machine's own processor (build_app.py says when).
build_app.py runs this in a child process beside the app's own steps, which read
nothing of it.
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
# The server's packages that load compiled code, their own or another package's.
COMPILED = ("bcrypt", "sharp", "@wppconnect-team/wppconnect")

# api/ entries the server writes at run time, or that a runtime never needs
# (upstream's git hooks and editor settings included).
API_SKIP = {"log", "uploads", "WhatsAppImages", "wppconnect_tokens", "tokens", "userDataDir",
            "src", "docs", ".git", ".github", ".husky", ".vscode"}


def node_version():
    with open(os.path.join(CLIENT, "node_download_config.py")) as fh:
        return re.search(r'NODE_VERSION\s*=\s*"([^"]+)"', fh.read()).group(1)


def build(node_dir):
    """client/api, made by the Node in *node_dir*. Exits when it was not made: the app
    must not ship an older or half-made one.

    npm installs the packages of the app's processor, which that Node may not share, and
    no Chrome: the app downloads its own on the user's computer."""
    env = dict(os.environ, PATH=os.path.join(node_dir, "bin") + os.pathsep + os.environ["PATH"],
               npm_config_os="darwin", npm_config_cpu=NODE_ARCH, PUPPETEER_SKIP_DOWNLOAD="1")
    code = subprocess.run([sys.executable, "-u", os.path.join(ROOT, "setup_api.py")], env=env,
                          cwd=ROOT).returncode
    if code != 0:
        sys.exit(f"setup_api.py failed (exit {code})")
    if not os.path.isdir(os.path.join(CLIENT, "api", "dist")):
        sys.exit("setup_api.py did not produce client/api/dist")


def stage(node_dir, destination):
    """Copies the runtime, with the Node in *node_dir*, to *destination*, replacing what
    is there."""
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
    # the next build (runtime_prune.py). It is the copy's Node that looks for what is
    # left: Rosetta translates each file of an Intel program, and this one takes 20 s.
    left_out, missing = runtime_prune.bundle_node_modules(
        api_src, os.path.join(destination, "api"), os.path.join(destination, "node", "node"), NODE_ARCH)
    if missing:
        sys.exit(f"the pruned runtime cannot load: {', '.join(missing)}")
    print(f"   {left_out} packages left out", flush=True)
    check_it_loads(destination)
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


def check_it_loads(destination):
    """The app's Node loads the packages with compiled code, from the copy the app gets.
    Another Node may have built them, and nothing else loads them with this one; and no
    import names what sharp loads for its processor, which npm can leave out in silence."""
    load = "for (const name of process.argv.slice(1)) require(name); process.exit()"
    tried = subprocess.run([os.path.join(destination, "node", "node"), "-e", load, *COMPILED],
                           cwd=os.path.join(destination, "api"), capture_output=True, text=True)
    if tried.returncode != 0:
        sys.exit("the app's Node does not load the server's packages (with --no-api, client/api "
                 f"may be another processor's):\n{tried.stderr[-3000:]}")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("node_dir")
    parser.add_argument("destination")
    parser.add_argument("--build-with", metavar="NODE_DIR", help="default: node_dir")
    parser.add_argument("--no-build", action="store_true", help="take client/api as it is")
    a = parser.parse_args(argv)
    # The log of a child process has no times of its own.
    began = time.monotonic()
    if not a.no_build:
        build(a.build_with or a.node_dir)
    built = time.monotonic()
    stage(a.node_dir, a.destination)
    print(f"   client/api: {built - began:.0f} s, its copy for the app: {time.monotonic() - built:.0f} s",
          flush=True)


if __name__ == "__main__":
    main()
