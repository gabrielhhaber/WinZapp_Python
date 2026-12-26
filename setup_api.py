#!/usr/bin/env python3
"""
WinZapp — WPPConnect Server setup script.

Clones the WPPConnect Server repository into client/api/ and optionally checks
out a specific tag. After cloning, follow the build instructions printed at
the end to compile the API before running build.py.

Configuration (via .env at the project root):
  WPPCONNECT_TAG_VERSION  — git tag to pin to, overriding the default. Leave
                            unset or empty to install what Help > Force
                            reinstall installs: the newest release approved
                            for client/wpp_minimum_version.txt in
                            client/wpp_approved_versions.json on main, else
                            that pin. CI always builds the pin. This script
                            never tracks the newest upstream release: WinZapp's
                            patches follow the server by hand, so an unapproved
                            one is a version it was not validated against.

Usage:
  uv run setup-api
  venv\\Scripts\\python.exe setup_api.py
"""

import json
import os
import re
import shutil
import subprocess
import sys

# ---------------------------------------------------------------------------

ROOT_DIR         = os.path.dirname(os.path.abspath(__file__))
CLIENT_API_DIR   = os.path.join(ROOT_DIR, "client", "api")
API_PATCHES_DIR  = os.path.join(ROOT_DIR, "client", "api_patches")
WPPCONNECT_REPO  = "https://github.com/wppconnect-team/wppconnect-server.git"

# client/core/wppconnect_host_layer_patch.py is the single source of truth
# for the host.layer.js pairing-code patch text — shared with
# ApiSetupDialog (client/ui/dialogs/api_setup.py), which needs the exact
# same patch applied through the real end-user install flow. It's a
# zero-dependency module (no wx, nothing else from client/), so importing
# it here doesn't pull in anything setup_api.py couldn't already run before
# client-side dependencies are installed.
_CLIENT_DIR = os.path.join(ROOT_DIR, "client")
if _CLIENT_DIR not in sys.path:
    sys.path.insert(0, _CLIENT_DIR)
# winzapp_tools.build_env is stdlib-only for the same reason, and holds the
# Node.js decisions build.py already makes. ROOT_DIR is sys.path[0] for
# `python setup_api.py` whatever the working directory, and on the path
# already under `uv run setup-api`; inserting it keeps an embedded or
# exec'd caller working too.
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from node_download_config import NODE_VERSION  # noqa: E402
from core.npm_environment import npm_environment  # noqa: E402
from winzapp_tools.build_env import (  # noqa: E402
    node_major,
    portable_node_version,
    system_node_is_refused,
)

# The escape hatch for the Node this gate has no evidence about — a major it
# refuses that a fork has nonetheless verified. Named in the refusal itself,
# so nobody has to read this file to get unblocked.
ALLOW_SYSTEM_NODE_ENV = "WINZAPP_ALLOW_SYSTEM_NODE"


def _homologated_major() -> str:
    """The major of NODE_VERSION, for messages that talk about the line."""
    major = node_major(NODE_VERSION)
    return str(major) if major is not None else NODE_VERSION

# Files WinZapp patches on top of upstream wppconnect-server. client/api_patches/
# is the permanent, always-git-tracked source of truth for all of these —
# preferred below over whatever (if anything) happens to still be sitting in
# client/api/ right before it gets wiped. That "stash what's currently there"
# fallback used to be the ONLY restore path, and is worthless the moment
# client/api/ is already gone (e.g. a user deletes it before reinstalling,
# reported live as every patch silently regressing to whatever old snapshot
# happened to get stashed months earlier) — client/api_patches/ never has
# that problem since it's never inside the folder that gets deleted.
#
# These are FULL-FILE restores, so any upstream change to one of them is
# silently discarded on the next setup run. That is the intended trade — our
# copies are the patches — but it means a server bump has to be read as "what
# did upstream change in these files", not only "does it still build".
# .github/scripts/audit_wpp_upgrade.py reads the two lists below and answers
# exactly that question against a candidate tag.
#
# Audited at wppconnect-server 2.10.18 (2026-09-07). 2.10.17 added the Manager
# dashboard and wired it into four of them (jest.config.js, src/index.ts,
# src/util/createSessionUtil.ts, src/types/express/index.d.ts); every one of
# those hooks is an emitManager()/installManager*() call feeding a web UI
# WinZapp does not use, so dropping them costs nothing. The one substantive
# change, `io: Socket` -> `io: Server` in the express typings, our copy already
# carried as `Server as Socket`. 2.10.18 itself touched no source file at all —
# it is a dependency bump moving @wppconnect-team/wppconnect from ^2.2.7 to
# ^2.3.3, which is why the homologated pin had to reach 2.3.3 first.
#
# package.json is NOT in this list — see _merge_package_json_dependencies().
# It used to be a full-file overwrite like the others, which meant its
# "version" field (WPPConnect Server's own self-reported version — what
# WppUpdateChecker compares against the latest GitHub release) came from
# whatever was checked into api_patches/package.json at the time, not from
# whatever tag was actually cloned/checked out here. Reported live: WinZapp
# insisting its installed version was still 2.10.0 on a build that had
# genuinely cloned/built 2.10.1, because api_patches/package.json's own
# "version" field had gone stale.
CUSTOM_ROOT_FILES = [
    "start.js",
    "config.json",
    ".eslintrc.json",
    ".prettierrc",
    ".prettierignore",
    "jest.config.js",
]
CUSTOM_SRC_FILES = [
    # Upstream's own tests of what WinZapp replaces, describing WinZapp's
    # version, so that the whole Jest suite passes (CI runs it).
    "src/config.test.ts",
    "src/middleware/statusConnection.test.ts",
    "src/tests/middleware/statusConnection.test.ts",
    "src/tests/middleware/statusConnectionDedup.test.ts",
    "src/tests/util/contactToArray.test.ts",
    "src/tests/util/createSessionUtil.test.ts",
    "src/tests/fetchablePorts.cjs",
    "src/tests/util/fetchablePorts.test.ts",
    "src/tests/controller/checkConnectionState.test.ts",
    "src/tests/controller/deviceController.test.ts",
    "src/tests/controller/errorResponseGuards.test.ts",
    "src/tests/controller/mediaCachePrivacy.test.ts",
    "src/tests/controller/responseMiddleware.test.ts",
    "src/tests/controller/sessionLifecycle.test.ts",
    "src/config.ts",
    "src/index.ts",
    "src/util/callMediaBridge.ts",
    "src/util/voipInitPolicy.ts",
    "src/util/groupCallRuntime.ts",
    "src/util/callLinkRuntime.ts",
    "src/util/chatListsRuntime.ts",
    "src/util/pinnedMessagesRuntime.ts",
    "src/util/pollRuntime.ts",
    "src/controller/pollController.ts",
    "src/util/communityCommentsRuntime.ts",
    "src/util/announcementReplyBridge.ts",
    "src/util/channelsWatchBridge.ts",
    "src/tests/util/channelsWatchBridge.test.ts",
    "src/util/chatClearedBridge.ts",
    "src/util/messageStarBridge.ts",
    "src/util/messageStatePageBridge.ts",
    "src/util/messageDeleteBridge.ts",
    "src/util/chatSettingsBridge.ts",
    "src/util/chatTimerBridge.ts",
    "src/util/mediaAddress.ts",
    "src/util/mediaReuploadBridge.ts",
    "src/util/mediaReupload.ts",
    "src/util/messagePinBridge.ts",
    "src/util/chatDeletedBridge.ts",
    "src/util/groupMetadataBridge.ts",
    "src/util/contactStateBridge.ts",
    "src/util/profilePictureBridge.ts",
    "src/util/blockStateBridge.ts",
    "src/util/privacyEventsBridge.ts",
    "src/tests/util/chatClearedBridge.test.ts",
    "src/util/eventsRuntime.ts",
    "src/util/eventsWatchBridge.ts",
    "src/controller/eventController.ts",
    "src/controller/scheduleController.ts",
    "src/util/scheduledRuntime.ts",
    "src/tests/util/scheduledRuntime.test.ts",
    "src/tests/util/eventsRuntime.test.ts",
    "src/tests/util/eventsWatchBridge.test.ts",
    "src/util/callParticipantsBridge.ts",
    "src/tests/util/callParticipantsBridge.test.ts",
    "src/controller/communityCommentsController.ts",
    "src/tests/controller/communityCommentsController.test.ts",
    "src/controller/channelsPanelController.ts",
    "src/tests/controller/channelsPanelController.test.ts",
    "src/controller/communityOverviewController.ts",
    "src/tests/controller/communityOverviewController.test.ts",
    "src/controller/communityJoinController.ts",
    "src/tests/controller/communityJoinController.test.ts",
    "src/controller/statusDeleteController.ts",
    "src/tests/controller/statusDeleteController.test.ts",
    "src/controller/statusViewersController.ts",
    "src/tests/controller/statusViewersController.test.ts",
    "src/controller/statusSeenController.ts",
    "src/tests/controller/statusSeenController.test.ts",
    "src/controller/pageHeapController.ts",
    "src/tests/controller/pageHeapController.test.ts",
    "src/controller/orderConfirmController.ts",
    "src/tests/controller/orderConfirmController.test.ts",
    "src/controller/buttonReplyController.ts",
    "src/tests/controller/buttonReplyController.test.ts",
    "src/controller/communityAdminController.ts",
    "src/tests/controller/communityAdminController.test.ts",
    "src/controller/groupMembershipRequestsController.ts",
    "src/tests/controller/groupMembershipRequestsController.test.ts",
    "src/controller/commerceController.ts",
    "src/tests/controller/commerceController.test.ts",
    "src/controller/contactDetailsController.ts",
    "src/tests/controller/contactDetailsController.test.ts",
    "src/controller/contactSafetyController.ts",
    "src/tests/controller/contactSafetyController.test.ts",
    "src/controller/pinnedMessagesController.ts",
    "src/util/privacyRuntime.ts",
    "src/util/profileRuntime.ts",
    "src/controller/privacyController.ts",
    "src/tests/controller/privacyController.test.ts",
    "src/controller/groupOperationsController.ts",
    "src/tests/controller/groupOperationsController.test.ts",
    "src/tests/controller/pinnedMessagesController.test.ts",
    "src/util/stickersRuntime.ts",
    "src/controller/stickersController.ts",
    "src/tests/controller/stickersController.test.ts",
    "src/tests/controller/mediaReuploadRoute.test.ts",
    "src/tests/util/mediaAddress.test.ts",
    "src/util/forwardRuntime.ts",
    "src/util/statusReactionRuntime.ts",
    "src/util/quotedMessagePreflight.ts",
    "src/util/lidNumberPage.ts",
    "src/util/messageStampRepair.ts",
    "src/util/unanchoredMessagePaging.ts",
    "src/util/contactPresenceRuntime.ts",
    "src/util/contactPresenceBridge.ts",
    "src/util/groupPresenceBridge.ts",
    "src/util/onlinePresenceDiagnostics.ts",
    "src/util/listChatsDiag.ts",
    "src/util/createSessionUtil.ts",
    "src/util/sessionUtil.ts",
    "src/util/functions.ts",
    "src/util/logger.ts",
    "src/util/tokenStore/fileTokenStory.ts",
    "src/middleware/statusConnection.ts",
    "src/middleware/auth.ts",
    "src/middleware/socketAuth.ts",
    "src/dto/sync.ts",
    "src/middleware/instrumentation.ts",
    "src/errors/domain.ts",
    "src/middleware/errorHandler.ts",
    "src/services/messageResolver.ts",
    "src/types/express/index.d.ts",
    "src/tests/middleware/instrumentation.test.ts",
    "src/tests/util/logger.test.ts",
    "src/tests/dto/sync.test.ts",
    "src/tests/middleware/errorHandler.test.ts",
    "src/tests/controller/contactSaveController.test.ts",
    "src/controller/callController.ts",
    "src/controller/chatListsController.ts",
    "src/controller/contactSaveController.ts",
    "src/controller/deviceController.ts",
    "src/controller/messageController.ts",
    "src/controller/sessionController.ts",
    "src/controller/statusController.ts",
    "src/routes/index.ts",
    "decrypt.js",
]


def _load_env() -> dict:
    """Parse the root .env file and return a key→value dict."""
    env_path = os.path.join(ROOT_DIR, ".env")
    result = {}
    if not os.path.isfile(env_path):
        return result
    with open(env_path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            result[key.strip()] = value.strip()
    return result


# WinZapp's own npm cache and config (core/npm_environment.py), at the same
# place a dev run started from client/ keeps it: global_dir("npm") resolves
# to client/data/global/npm there. Not global_dir() itself, which resolves
# against the working directory and would put a data/ folder wherever this
# script happens to be run from.
NPM_DIR = os.path.join(ROOT_DIR, "client", "data", "global", "npm")


def _npm_env() -> dict:
    return npm_environment(os.environ, NPM_DIR, CLIENT_API_DIR)


def _run(cmd: list, cwd: str = None, env: dict = None):
    # subprocess.run() with a bare command name (no shell=True, no
    # explicit .cmd/.exe suffix) can fail on Windows with
    # "[WinError 2] The system cannot find the file specified" for
    # commands installed as a .cmd/.bat shim — npm is the common case,
    # since Windows npm installs as npm.cmd, not npm.exe, and Windows'
    # CreateProcess (which subprocess.run ultimately uses) doesn't apply
    # PATHEXT resolution the way cmd.exe itself does. Resolving through
    # shutil.which() first finds the real .cmd/.exe path PATH would give
    # you, sidestepping the issue without needing shell=True (which has
    # its own quoting/injection concerns).
    if cmd and isinstance(cmd[0], str) and not os.path.isabs(cmd[0]):
        resolved = shutil.which(cmd[0])
        if resolved:
            cmd = [resolved] + cmd[1:]
    print(f"  $ {' '.join(str(c) for c in cmd)}")
    result = subprocess.run(cmd, cwd=cwd, env=env)
    if result.returncode != 0:
        print(f"\n[ERROR] Command failed (exit {result.returncode}).")
        sys.exit(result.returncode)


def npm_runs_under_portable_node(npm_bin: str) -> bool:
    """Whether this npm is the one launched as ``[node_bin, npm_bin]``.

    The portable npm is a .js file run by ``client/node/node.exe``; anything
    else is a shim ``_run()`` resolves through ``shutil.which()``, which
    launches whichever Node.js it was installed beside.

    Deliberately the single predicate for BOTH "how is npm invoked" and "does
    the system-Node gate apply", because the two cannot be allowed to drift:
    a toolchain assembled half from ``client/node/`` and half from PATH runs
    under the system Node while every local signal says otherwise.
    """
    return os.path.basename(npm_bin) == "npm-cli.js"


def _gate_system_node(node_bin: str) -> None:
    """Stop before spending a system Node.js this path is not verified on.

    Reached whenever npm will not run under ``client/node/``: a fresh checkout,
    a portable npm that failed its own health probe, a ``client/node/`` holding
    node.exe and no npm tree, and — permanently — every non-Windows run, since
    the portable runtime is a win-x64 archive and cannot exist there. That last
    one is why the advice below is platform-aware: telling a Linux developer to
    run ``build-onefile`` would send them after a Windows zip.

    Prints and exits rather than raising: the caller's handler reports "Node.js
    dependencies installation/build failed", which is the wrong sentence for a
    run that has not installed anything yet.
    """
    resolved = node_bin
    if not os.path.isabs(resolved):
        resolved = shutil.which(resolved) or ""
    installed = portable_node_version(resolved) if resolved else ""

    overridden = bool(os.environ.get(ALLOW_SYSTEM_NODE_ENV, "").strip())

    if system_node_is_refused(installed, NODE_VERSION):
        # Announced only where it changes the outcome. Checking it first meant
        # somebody who left it set was told they were using v22.22.2 "instead
        # of the homologated v22.22.2".
        if overridden:
            print(
                f"[WARNING] {ALLOW_SYSTEM_NODE_ENV} is set; using system "
                f"Node.js v{installed}, which is not the homologated "
                f"{_homologated_major()}.x line."
            )
            return
        # Plain ASCII, deliberately. A Windows console on cp1252 renders the
        # em dashes the rest of this script prints as mojibake, which is
        # survivable in a progress line and not in the one message whose whole
        # job is to be read at the moment everything stopped.
        print(
            f"\n[ERROR] System Node.js v{installed} is not on the homologated "
            f"{_homologated_major()}.x line (v{NODE_VERSION}), and this setup "
            "is only verified there."
        )
        print(
            "        Newer majors fail in a way that never names Node: on v26 "
            "the Chromium download stops two files in, reports no error, and "
            "every later run then fails on the half-extracted folder it left "
            "behind."
        )
        print("        Any of these gets you going:")
        if sys.platform == "win32":
            # Not offered off Windows: client/node/ is a win-x64 archive
            # (client/node_download_config.py), so there is nothing to
            # provision and this line would send somebody after a Windows zip.
            print(
                "          * Build once. `uv run build-onefile` provisions "
                f"client/node/ with v{NODE_VERSION}, which this script prefers."
            )
        print(
            f"          * Switch this shell to Node {_homologated_major()}.x "
            "(nvm, fnm, volta)."
        )
        print(
            f"          * Set {ALLOW_SYSTEM_NODE_ENV}=1 to use it anyway, if "
            "you have verified this major yourself."
        )
        sys.exit(1)

    if not installed:
        # Only an answer refuses. A probe that could not speak is not a
        # verdict, and npm install fails loudly a moment later if Node really
        # is broken — see system_node_is_refused()'s docstring.
        print(
            "[WARNING] Could not read the system Node.js version; continuing. "
            f"This setup is verified on v{NODE_VERSION}."
        )
        return

    print(f"[INFO] Using system Node.js v{installed} (homologated: v{NODE_VERSION}).")


def _current_tag(cwd: str) -> str:
    """Return the tag the working tree is currently checked out at exactly,
    or "" if HEAD isn't exactly on a tag (detached at an arbitrary commit,
    or on a branch)."""
    result = subprocess.run(
        ["git", "describe", "--tags", "--exact-match"], cwd=cwd,
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


# The only dependency entries WinZapp actually overrides on top of whatever
# upstream wppconnect-server ships for a given tag. Deliberately a narrow,
# explicit list rather than merging api_patches/package.json's entire
# "dependencies" block wholesale — the latter would also silently roll back
# every OTHER dependency to whatever version happened to be frozen in
# api_patches/ at some earlier point, undoing legitimate upstream bumps on
# every future tag this script prepares.
_PATCHED_DEPENDENCY_KEYS = [
    "@wppconnect-team/wppconnect",  # Exact runtime pair homologated by WinZapp.
    "@wppconnect/wa-js",            # Prevent npm from changing browser APIs
                                     # during a reinstall of the same server.
    "prom-client",  # imported by src/middleware/instrumentation.ts, which is
                    # WinZapp's own patch. Upstream happens to declare it too,
                    # but under devDependencies — so our production import is
                    # satisfied today only because both installers run a plain
                    # `npm install`. Listing it here means the merge writes it
                    # into dependencies regardless of what upstream does with
                    # its own copy. npm accepts the entry appearing in both
                    # blocks (verified with `npm install --dry-run`).
    "zod",  # runtime schema for the sync endpoints' response contracts
            # (src/dto/sync.ts). Declared here because the controllers import
            # it at runtime — it is not a build-only tool.
    "qrcode",  # required at runtime by WinZapp's own getQrCode patch to
               # host.layer.js (client/core/wppconnect_host_layer_patch.py),
               # which renders the QR PNG from the payload wa-js returns
               # instead of scraping it out of the DOM. Same shape as
               # prom-client above: upstream wppconnect-server declares it
               # today, but the wppconnect library whose node_modules our
               # patched file lives in does not, so the require() only
               # resolves via npm hoisting. (The library is deliberately not
               # named in full here — test_wppconnect_itself_is_no_longer_pinned
               # greps this block for it to prove nobody re-pinned it.) If
               # upstream drops it the patch degrades silently: base64Image comes back
               # empty, websocket_client.py discards the event as carrying
               # nothing usable, and the user watches an empty QR box with
               # only a log line to show for it.
    "@ffmpeg-installer/ffmpeg",  # vendors a real ffmpeg binary via npm — WinZapp's
                                  # own Python side shells out to it directly
                                  # (main.py: _find_api_ffmpeg/_convert_wav_to_ogg)
                                  # to encode voice messages to OGG/Opus; upstream
                                  # wppconnect-server does not declare it at all.
]

# Executable WPPConnect/WA-JS code is pinned to the exact pair validated with
# this WinZapp patch set. Upstream uses caret ranges, so a plain npm install of
# the same WPPConnect Server tag previously changed these APIs underneath an
# unchanged WinZapp build. @wppconnect/wa-version remains transitively updated:
# it is the expiring WhatsApp HTML catalogue, not the executable adapter API.


def _recover_upstream_package_json():
    """Bring client/api/package.json back when it went missing from a clone
    that already exists.

    _merge_package_json_dependencies() patches the file in place and bails out
    silently when it isn't there, which is right for a fresh clone (npm install
    would run against upstream's own file a moment later) but leaves nothing to
    run at all when the file was deleted from an existing client/api/ — npm
    then dies with `ENOENT: no such file or directory, open '.../package.json'`
    and the whole setup aborts. That is not hypothetical: `git rm`-ing the
    client/api/ copies out of WinZapp's own repo deletes them from every
    developer's working tree on the next pull, package.json included.

    client/api/ is itself a clone of wppconnect-server, so its own git checkout
    is the correct source — that restores the real upstream file for the tag on
    disk, which is exactly what the merge below expects to patch. api_patches/
    is only a last resort here: its "version" field is a frozen snapshot, and
    handing that to WppUpdateChecker is the stale-version bug described above.
    """
    pkg_path = os.path.join(CLIENT_API_DIR, "package.json")
    if os.path.isfile(pkg_path):
        return
    if os.path.isdir(os.path.join(CLIENT_API_DIR, ".git")):
        print("[WARNING] client/api/package.json is missing — restoring it from the clone.")
        result = subprocess.run(
            ["git", "checkout", "--", "package.json"], cwd=CLIENT_API_DIR
        )
        if result.returncode == 0 and os.path.isfile(pkg_path):
            print("[OK] Restored client/api/package.json from upstream.")
            return
        print(f"[WARNING] git checkout of package.json failed (exit {result.returncode}).")
    patch_path = os.path.join(API_PATCHES_DIR, "package.json")
    if os.path.isfile(patch_path):
        import shutil as _shutil
        _shutil.copy2(patch_path, pkg_path)
        print(
            "[WARNING] Copied client/api_patches/package.json as a fallback — its "
            "'version' field is a frozen snapshot and may not match the tag on disk."
        )


def _restore_custom_files(custom_contents: dict):
    """Write every patched file back into client/api/.

    Runs on EVERY path through main(), not just after a clone or a tag
    checkout. It used to be called only inside those two branches, so the most
    common invocation of all — `python setup_api.py` against a client/api/ that
    already exists, with no WPPCONNECT_TAG_VERSION set — skipped it entirely
    and rebuilt the API from whatever happened to be on disk. Two ways that
    bites: a patched file edited/deleted directly in client/api/ was never put
    back (npm run build then compiled vanilla upstream, silently), and a
    client/api/ missing its patches could not be repaired by re-running this
    script at all, which is the one thing it exists to do.
    """
    for rel_path, content in custom_contents.items():
        dest_path = os.path.join(CLIENT_API_DIR, rel_path)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "wb") as f:
            f.write(content)
        print(f"[INFO] Restored custom file: {rel_path}")


from core.wppconnect_host_layer_patch import (
    patch_host_layer_source as _patch_host_layer_source,
)
from core.wppconnect_status_layer_patch import ALL_PATCHES as _STATUS_LAYER_PATCHES
from core.wppconnect_status_layer_patch import ALTERNATIVE_ORIGINALS as _STATUS_LAYER_ALTERNATIVES
from core.wppconnect_sender_layer_patch import ALL_PATCHES as _SENDER_LAYER_PATCHES
from core.wppconnect_sender_layer_patch import patch_sender_layer_source as _patch_sender_layer_source
from core.wppconnect_welcome_layer_patch import ALL_PATCHES as _WELCOME_LAYER_PATCHES
from core.wppconnect_welcome_layer_patch import (
    latest_version_dependency_is_gone as _welcome_latest_version_dependency_is_gone,
)
from core.wppconnect_wa_js_patch import patch_wa_js_bundle as _patch_wa_js_bundle_file
from core.wppconnect_wa_js_patch import patch_chat_lookup_bundle as _patch_chat_lookup_bundle_file
from core.wppconnect_newsletter_chat_patch import (
    patch_newsletter_chat_bundle as _patch_newsletter_chat_bundle_file)
from core.wppconnect_wa_js_loader_patch import (
    patch_meta_loader_bundle as _patch_meta_loader_bundle_file)
from core.wppconnect_browser_layer_patch import patch_browser_controller as _patch_browser_controller_file
from core.wpp_runtime import homologated_wpp_tag


def _patch_wppconnect_host_layer(client_api_dir: str = None) -> bool:
    """Patch @wppconnect-team/wppconnect's compiled host.layer.js: the
    phone-number pairing code must stop regenerating on every QR-code
    rotation WITHOUT freezing forever if it should ever need a refresh
    (WinZapp issue #8), and a failed pairing-code request must report the
    real browser-side error rather than the minified "t: t" that crossing
    the CDP exception boundary raw produces. See
    client/core/wppconnect_host_layer_patch.py's module docstring for the
    full v0 (upstream bug)/v1 (unsafe)/v2/v3 history.

    This lives in node_modules (a vendored dependency of WPPConnect Server,
    not WPPConnect Server itself), so it can't go through the
    api_patches/ full-file-restore mechanism — npm install rebuilds
    node_modules from scratch every time, so this must run AFTER npm
    install, same as the existing decrypt.js patch right above this call.

    The actual search-and-replace lives in patch_host_layer_source() so
    this and ApiSetupDialog's copy can't drift apart. Idempotent, and
    best-effort: if the installed wppconnect version no longer matches a
    known source text (e.g. a future upstream release), it warns and leaves
    that part of the file untouched rather than corrupting it or crashing.
    """
    if client_api_dir is None:
        client_api_dir = CLIENT_API_DIR
    host_layer_path = os.path.join(
        client_api_dir, "node_modules", "@wppconnect-team", "wppconnect",
        "dist", "api", "layers", "host.layer.js",
    )
    if not os.path.isfile(host_layer_path):
        print("[WARNING] host.layer.js not found — skipping pairing-code patch.")
        return False

    with open(host_layer_path, encoding="utf-8") as f:
        content = f.read()

    patched, notes, ok = _patch_host_layer_source(content)
    if patched != content:
        with open(host_layer_path, "w", encoding="utf-8") as f:
            f.write(patched)

    for note in notes:
        if "DID NOT MATCH" in note:
            print(
                f"[WARNING] host.layer.js — {note} The installed "
                "@wppconnect-team/wppconnect version may have changed this "
                "file; please report this to the WinZapp maintainers."
            )
        else:
            print(f"[OK] host.layer.js — {note}")
    return ok


def _patch_wppconnect_status_layer(client_api_dir: str = None) -> bool:
    """Patch @wppconnect-team/wppconnect's compiled status.layer.js so
    posting a status (text/image/video) actually reports whether it
    succeeded, instead of always reporting success — see
    client/core/wppconnect_status_layer_patch.py's module docstring for the
    root cause (a missing async/await/return in three methods there,
    inconsistent with every other evaluateAndReturn() call in this same
    package).

    Idempotent (each of the three patches is independently a no-op once
    applied) and best-effort — a mismatched method is logged and skipped
    rather than corrupting the file.
    """
    if client_api_dir is None:
        client_api_dir = CLIENT_API_DIR
    status_layer_path = os.path.join(
        client_api_dir, "node_modules", "@wppconnect-team", "wppconnect",
        "dist", "api", "layers", "status.layer.js",
    )
    if not os.path.isfile(status_layer_path):
        print("[WARNING] status.layer.js not found — skipping status-posting-result patch.")
        return False

    with open(status_layer_path, encoding="utf-8") as f:
        content = f.read()

    applied = 0
    already = 0
    missing = 0
    for (original, patched), alternatives in zip(
        _STATUS_LAYER_PATCHES, _STATUS_LAYER_ALTERNATIVES
    ):
        if patched in content:
            already += 1
            continue
        source = next((t for t in (original, *alternatives) if t in content), None)
        if source is None:
            missing += 1
        else:
            content = content.replace(source, patched, 1)
            applied += 1

    if applied:
        with open(status_layer_path, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"[OK] Patched status.layer.js — {applied} status-posting method(s) now correctly report success/failure.")
    elif already == len(_STATUS_LAYER_PATCHES):
        print("[INFO] status.layer.js status-posting-result patch already applied.")
    if missing:
        print(
            f"[WARNING] status.layer.js: {missing} status-posting method(s) did not match "
            "the expected upstream source — skipping those (the installed "
            "@wppconnect-team/wppconnect version may have changed this file)."
        )
    return missing == 0


def _patch_wppconnect_sender_layer(client_api_dir: str = None) -> bool:
    """Patch @wppconnect-team/wppconnect's compiled sender.layer.js so a
    failed sendFile() (e.g. every video-message send, currently) reports
    the real browser-side error instead of the opaque, minified
    {"name":"t","message":"t"} that crossing the CDP exception boundary
    raw currently produces — see
    client/core/wppconnect_sender_layer_patch.py's module docstring.

    Idempotent and best-effort, same pattern as the host/status layer
    patches right above.
    """
    if client_api_dir is None:
        client_api_dir = CLIENT_API_DIR
    sender_layer_path = os.path.join(
        client_api_dir, "node_modules", "@wppconnect-team", "wppconnect",
        "dist", "api", "layers", "sender.layer.js",
    )
    if not os.path.isfile(sender_layer_path):
        print("[WARNING] sender.layer.js not found — skipping sendFile error-detail patch.")
        return False

    with open(sender_layer_path, encoding="utf-8") as f:
        content = f.read()

    applied = 0
    already = 0
    missing = 0
    for original, patched in _SENDER_LAYER_PATCHES:
        if patched in content:
            already += 1
        elif original in content:
            content = content.replace(original, patched, 1)
            applied += 1
        else:
            missing += 1

    # patch_sender_layer_source() additionally migrates a couple of
    # transitional intermediate states from this patch's own iterative
    # development (a chunked-upload variant missing the MediaGatingUtils
    # 1 GB override, and an even earlier chunking-threshold marker) that
    # the literal ALL_PATCHES pairs above don't cover on their own — see
    # that function's own docstring. Idempotent no-op on content the loop
    # above already brought fully up to date.
    migrated = _patch_sender_layer_source(content)
    if migrated != content:
        content = migrated
        applied += 1

    if applied:
        with open(sender_layer_path, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"[OK] Patched sender.layer.js — {applied} sendFile error(s) now report real detail instead of minified junk.")
    elif already == len(_SENDER_LAYER_PATCHES):
        print("[INFO] sender.layer.js sendFile error-detail patch already applied.")
    if missing:
        print(
            f"[WARNING] sender.layer.js: {missing} method(s) did not match "
            "the expected upstream source — skipping those (the installed "
            "@wppconnect-team/wppconnect version may have changed this file)."
        )
    return missing == 0


def _patch_wppconnect_welcome_layer(client_api_dir: str = None) -> bool:
    """Patch @wppconnect-team/wppconnect's compiled controllers/welcome.js
    so a plain CommonJS require() of the ESM-only `latest-version` package
    doesn't crash the whole server on startup (Node 20+) — see
    client/core/wppconnect_welcome_layer_patch.py's module docstring for
    why the replacement must be a bare function, not `{ default: fn }`.

    Idempotent and best-effort, same pattern as the other layer patches
    above.
    """
    if client_api_dir is None:
        client_api_dir = CLIENT_API_DIR
    welcome_layer_path = os.path.join(
        client_api_dir, "node_modules", "@wppconnect-team", "wppconnect",
        "dist", "controllers", "welcome.js",
    )
    if not os.path.isfile(welcome_layer_path):
        print("[WARNING] welcome.js not found — skipping latest-version ESM patch.")
        return False

    with open(welcome_layer_path, encoding="utf-8") as f:
        content = f.read()

    if _welcome_latest_version_dependency_is_gone(content):
        print(
            "[INFO] welcome.js does not import latest-version at all "
            "(wppconnect >= 2.3.2 asks the registry over fetch) — nothing to patch."
        )
        return True

    applied = 0
    already = 0
    missing = 0
    for original, patched in _WELCOME_LAYER_PATCHES:
        if patched in content:
            already += 1
        elif original in content:
            content = content.replace(original, patched, 1)
            applied += 1
        else:
            missing += 1

    if applied:
        with open(welcome_layer_path, "w", encoding="utf-8") as f:
            f.write(content)
        print("[OK] Patched welcome.js — latest-version ESM require no longer crashes startup on Node 20+.")
    elif already == len(_WELCOME_LAYER_PATCHES):
        print("[INFO] welcome.js latest-version ESM patch already applied.")
    if missing:
        print(
            f"[WARNING] welcome.js: {missing} pattern(s) did not match "
            "the expected upstream source — skipping those (the installed "
            "@wppconnect-team/wppconnect version may have changed this file)."
        )
    return missing == 0


def _patch_wa_js_bundle(client_api_dir: str = None) -> bool:
    """Patch @wppconnect/wa-js's compiled bundle so a message to Meta AI is
    sent without a persona id, the way WhatsApp Web sends it, instead of
    failing with a TypeError when the bot profile has not loaded (WinZapp
    issue #365) — see client/core/wppconnect_wa_js_patch.py's module
    docstring. The search-and-replace and the file handling both live there,
    so this and ApiSetupDialog's call can't drift apart.
    """
    ok, note = _patch_wa_js_bundle_file(client_api_dir or CLIENT_API_DIR)
    print(f"[{'OK' if ok else 'WARNING'}] {note}")
    return ok


def _patch_chat_lookup_bundle(client_api_dir: str = None) -> bool:
    """Use WhatsApp's cache-aware action rather than its low-level DB lookup."""
    ok, note = _patch_chat_lookup_bundle_file(client_api_dir or CLIENT_API_DIR)
    print(f"[{'OK' if ok else 'WARNING'}] {note}")
    return ok


def _patch_newsletter_chat_bundle(client_api_dir: str = None) -> bool:
    """A post to a channel finds the channel's chat (NewsletterStore)."""
    ok, note = _patch_newsletter_chat_bundle_file(client_api_dir or CLIENT_API_DIR)
    print(f"[{'OK' if ok else 'WARNING'}] {note}")
    return ok


def _patch_meta_loader_bundle(client_api_dir: str = None) -> bool:
    """WhatsApp Web's login-only page: wa-js stops re-requiring the modules it
    never defines, so WPP.isReady and the QR code arrive."""
    ok, note = _patch_meta_loader_bundle_file(client_api_dir or CLIENT_API_DIR)
    print(f"[{'OK' if ok else 'WARNING'}] {note}")
    return ok


def _patch_wppconnect_browser(client_api_dir: str = None) -> bool:
    """Patch @wppconnect-team/wppconnect's compiled controllers/browser.js so
    injectApi() waits longer than puppeteer's default 30 s for WhatsApp Web to
    be ready (issue #414) — see client/core/wppconnect_browser_layer_patch.py's
    module docstring. The search-and-replace and the file handling both live
    there, so this and ApiSetupDialog's call can't drift apart.
    """
    ok, note = _patch_browser_controller_file(client_api_dir or CLIENT_API_DIR)
    print(f"[{'OK' if ok else 'WARNING'}] {note}")
    return ok


def _merge_package_json_dependencies():
    """Apply WinZapp's specific dependency patches onto whatever
    package.json the clone/checkout actually left on disk, instead of
    overwriting the whole file. Only the keys in _PATCHED_DEPENDENCY_KEYS are
    copied in from client/api_patches/package.json — "version", "name",
    scripts, and every other dependency all come from the real checked-out
    file, so WinZapp's own version-check (WppUpdateChecker /
    _get_installed_wpp_version()) keeps reflecting whatever was genuinely
    cloned/built rather than a value frozen in api_patches/ at some earlier
    point in time.
    """
    pkg_path = os.path.join(CLIENT_API_DIR, "package.json")
    patch_path = os.path.join(API_PATCHES_DIR, "package.json")
    if not (os.path.isfile(pkg_path) and os.path.isfile(patch_path)):
        return
    try:
        with open(pkg_path, encoding="utf-8") as f:
            pkg = json.load(f)
        with open(patch_path, encoding="utf-8") as f:
            patch = json.load(f)
    except Exception as e:
        print(f"[WARNING] Failed to merge package.json dependency patches: {e}")
        return
    patch_deps = patch.get("dependencies", {})
    deps = pkg.setdefault("dependencies", {})
    applied = 0
    for key in _PATCHED_DEPENDENCY_KEYS:
        if key in patch_deps:
            deps[key] = patch_deps[key]
            applied += 1
    with open(pkg_path, "w", encoding="utf-8") as f:
        json.dump(pkg, f, indent=2)
        f.write("\n")
    print(f"[INFO] Applied {applied} patched dependencies into package.json (version kept at {pkg.get('version', '?')})")


def directory_has_entries(path):
    """Is `path` a directory with anything in it?

    Answers True for a directory we cannot read, which is the conservative half:
    an unreadable client/api/ counts as an install, so the caller verifies it
    instead of cloning on top of files it could not see. A bare os.listdir()
    here raised PermissionError with a traceback ahead of every handled message
    below it — a locked folder, or one left by another Windows user, is exactly
    the case that deserves the friendlier path rather than the ugliest one.
    """
    if not os.path.isdir(path):
        return False
    try:
        return bool(os.listdir(path))
    except OSError:
        return True


# Directory entries that can appear inside client/api/ without anyone having
# installed WPPConnect Server there. Exactly one so far, and it is not a corner
# case — it is what every CI build does:
#
#   - name: Cache node_modules
#     uses: actions/cache@v4
#     with:
#       path: client/api/node_modules
#
# runs BEFORE setup_api.py, and restoring that cache creates client/api/ with
# node_modules and nothing else in it. directory_has_entries() then answers
# "an install is already here", the plan drops to "verify-snapshot", and the
# version can only be read off a package.json that does not exist yet — so
# every build after the first one to populate that cache died on
#
#   RuntimeError: Unmanaged client/api contains WPPConnect unknown, but
#   WinZapp requires 2.10.16.
#
# with no alpha published. (_recover_upstream_package_json() would have put
# that file back, but it runs after the check that raises.)
#
# Skipping the cached folder is the whole fix, and it costs nothing: the clone
# branch below already moves node_modules aside and restores it afterwards,
# which is precisely why the workflow caches that path in the first place.
_CACHE_ONLY_API_ENTRIES = {"node_modules"}


def api_dir_holds_an_install(path):
    """Does `path` contain a WPPConnect Server install, as opposed to a cache?

    Deliberately a separate question from directory_has_entries(): that one
    answers "is anything here at all", which is the right test for the folder
    itself and the wrong one for deciding whether to clone into it.
    """
    if not os.path.isdir(path):
        return False
    try:
        entries = os.listdir(path)
    except OSError:
        # Same conservative half as directory_has_entries(): a folder we cannot
        # read is verified, never cloned over.
        return True
    return any(entry not in _CACHE_ONLY_API_ENTRIES for entry in entries)


def plan_api_checkout(api_dir_exists, api_dir_nonempty,
                      git_has_head_and_config, tag):
    """Decide what has to happen to client/api/ before npm install runs.

    Split out of main() because the decision was otherwise only reachable by
    running the whole script — network clone and npm install included — so the
    branch a fresh checkout takes (every CI build: client/api/ is git-ignored
    and simply absent there) could only ever be "tested" by grepping the
    source, and a wrong answer survived two rounds of review that way.

    Returns {"clone": bool, "action": str}, where action is one of:
      "checkout"        — check the pinned tag out of a git clone we manage;
      "verify-snapshot" — an extracted/recovered client/api/ that is not a
                          clone we manage: either no .git at all (the common
                          case — a zip unpacked over the folder) or one too
                          partial to trust. Running git from it walks upward
                          into WinZapp's own repository and checks the
                          WPPConnect tag out *there*, so the version can only
                          be read off package.json;
      "none"            — unmanaged and nothing pinned: nothing safe to do.
    """
    # An *empty* client/api/ is not an install: a cancelled extraction, or a
    # folder someone created by hand, used to skip the clone and then fall into
    # "verify-snapshot", which raises "Unmanaged client/api contains WPPConnect
    # unknown". Treating it as absent restores the old behaviour of simply
    # cloning into it.
    already_cloned = bool(api_dir_exists and api_dir_nonempty)
    # Cloning creates a real .git, so every path that clones is one we manage,
    # by construction. Answering this from the directory as it looked *before*
    # the clone is what put every fresh install in "verify-snapshot" and left
    # the homologated tag permanently unchecked-out.
    managed = bool(git_has_head_and_config) or not already_cloned
    if managed:
        action = "checkout" if tag else "none"
    elif tag:
        action = "verify-snapshot"
    else:
        action = "none"
    return {"clone": not already_cloned, "action": action}


def main():
    from core.wa_version_setup import CatalogueSetupError, catalogue_setup

    with catalogue_setup(CLIENT_API_DIR, CLIENT_API_DIR) as refresh_catalogue:
        if refresh_catalogue is None:
            raise CatalogueSetupError('API catalogue is being changed by another process')
        return _main_with_catalogue(refresh_catalogue)


def tag_to_install(pin, environ=os.environ):
    """The approved release for *pin*, else *pin*: what users get from Help >
    Force reinstall (core/wpp_approved.py), with the same answer to a list that
    cannot be read. CI stays on the pin, so a commit always builds the same
    server and the build cache keyed on the pin file stays right."""
    if environ.get("CI"):
        return pin
    try:
        from config import GITHUB_REPO
        from core import wpp_approved
        entries = wpp_approved.parse_manifest(
            wpp_approved.fetch_manifest(GITHUB_REPO, "WinZapp setup_api"))
        # A checkout has no release number to weigh a min_winzapp against.
        return wpp_approved.best_approved(entries, pin, lambda _min_winzapp: False) or pin
    except Exception as exc:
        print(f"[WARNING] Could not read the approved WPPConnect list "
              f"({type(exc).__name__}); using the pin {pin}.")
        return pin


def _main_with_catalogue(refresh_catalogue):
    env = _load_env()
    tag = env.get("WPPCONNECT_TAG_VERSION", "").strip()
    if not tag:
        contract_path = os.path.join(ROOT_DIR, "client", "wpp_minimum_version.txt")
        tag = homologated_wpp_tag(contract_path)
        if tag:
            pin, tag = tag, tag_to_install(tag)
            print(f"[INFO] Using WPPConnect tag {tag} (homologated pin {pin}).")
    if not tag:
        # Installing "the newest release" is what this pin exists to prevent.
        print("[ERROR] No WPPConnect Server tag to install: client/wpp_minimum_version.txt "
              "is missing or unreadable and WPPCONNECT_TAG_VERSION is not set.")
        sys.exit(1)

    git_dir = os.path.join(CLIENT_API_DIR, ".git")
    api_dir_exists = os.path.isdir(CLIENT_API_DIR)
    plan = plan_api_checkout(
        api_dir_exists=api_dir_exists,
        api_dir_nonempty=api_dir_holds_an_install(CLIENT_API_DIR),
        git_has_head_and_config=(
            os.path.isfile(os.path.join(git_dir, "HEAD"))
            and os.path.isfile(os.path.join(git_dir, "config"))
        ),
        tag=tag,
    )
    already_cloned = not plan["clone"]

    # Gather the content to restore for every patched file, preferring
    # client/api_patches/ (permanent, always-tracked) over whatever
    # happens to still be sitting in client/api/ right now — the latter
    # is worthless as a source the moment client/api/ has already been
    # deleted, which is exactly when this restore matters most.
    #
    # Loaded up front, before the clone branch, because the single
    # _restore_custom_files() call at the end of main() consumes it on every
    # path — including the one that wipes and re-clones client/api/, which is
    # why it has to be read into memory *before* that happens. It used to be
    # populated only on the clone path, so checking out a tag against an
    # existing client/api/ raised NameError — and had that line been reached
    # with an empty dict instead, it would have been worse: `git checkout -f`
    # overwrites the patched files with upstream's, and nothing would have put
    # ours back.
    custom_contents = {}
    for rel_path in CUSTOM_ROOT_FILES + CUSTOM_SRC_FILES:
        patches_path = os.path.join(API_PATCHES_DIR, rel_path)
        stash_path = os.path.join(CLIENT_API_DIR, rel_path)
        if os.path.isfile(patches_path):
            with open(patches_path, "rb") as f:
                custom_contents[rel_path] = f.read()
            print(f"[INFO] Loaded {rel_path} from client/api_patches/")
        elif os.path.isfile(stash_path):
            with open(stash_path, "rb") as f:
                custom_contents[rel_path] = f.read()
            print(f"[INFO] client/api_patches/{rel_path} not found — stashed current client/api/{rel_path} instead")

    if already_cloned:
        print(f"[INFO] client/api/ already exists — skipping clone (checking for updates below).")
    else:
        print(f"[INFO] Cloning WPPConnect Server …")
        temp_node_modules = os.path.join(ROOT_DIR, "temp_node_modules")
        node_modules_path = os.path.join(CLIENT_API_DIR, "node_modules")
        has_node_modules = os.path.isdir(node_modules_path)
        if has_node_modules:
            try:
                if os.path.exists(temp_node_modules):
                    shutil.rmtree(temp_node_modules)
                shutil.move(node_modules_path, temp_node_modules)
                print("[INFO] Temporarily moved node_modules to preserve cache.")
            except Exception as e:
                print(f"[WARNING] Failed to move node_modules: {e}")
                has_node_modules = False

        if os.path.isdir(CLIENT_API_DIR):
            try:
                shutil.rmtree(CLIENT_API_DIR)
            except Exception as e:
                print(f"[WARNING] Failed to remove client/api: {e}")
        os.makedirs(os.path.dirname(CLIENT_API_DIR), exist_ok=True)
        _run(["git", "clone", WPPCONNECT_REPO, CLIENT_API_DIR])

        if has_node_modules:
            try:
                shutil.move(temp_node_modules, os.path.join(CLIENT_API_DIR, "node_modules"))
                print("[INFO] Restored node_modules cache successfully.")
            except Exception as e:
                print(f"[WARNING] Failed to restore node_modules: {e}")

    if plan["action"] == "checkout":
        current = _current_tag(CLIENT_API_DIR)
        if current == tag:
            print(f"[INFO] Already pinned to {tag}.")
        else:
            print(f"[INFO] WPPCONNECT_TAG_VERSION pinned — checking out {tag}.")
            _run(["git", "fetch", "--tags", "--force"], cwd=CLIENT_API_DIR)
            _run(["git", "checkout", "-f", tag], cwd=CLIENT_API_DIR)
    elif plan["action"] == "verify-snapshot":
        # An extracted/recovered API carries no `.git` of its own, or only a
        # partial one. Running git from it walks upward into WinZapp's own
        # repository and tries to check out the WPPConnect tag there. Never
        # cross that boundary.
        pkg_version = ""
        try:
            with open(os.path.join(CLIENT_API_DIR, "package.json"), encoding="utf-8") as fh:
                pkg_version = str(json.load(fh).get("version", ""))
        except Exception:
            pass
        expected = tag.lstrip("vV")
        if not pkg_version:
            # No package.json at all is not "the wrong version is installed",
            # it is "nothing is installed" — and saying so is what points at
            # the cause (something created client/api/ without cloning into
            # it, e.g. a restored cache; see _CACHE_ONLY_API_ENTRIES).
            raise RuntimeError(
                "client/api/ exists but has no readable package.json, so it is "
                "not a WPPConnect Server install. Something created the folder "
                "without cloning into it. Delete client/api/ (keeping "
                "node_modules if you want the cache) and run setup_api.py again."
            )
        if pkg_version != expected:
            # This script only ever runs from a dev checkout or CI (build.py
            # re-runs it on detected drift), never from the app — so the advice
            # has to be what works there. "Reinstall through WinZapp" belongs in
            # ApiSetupDialog, which is the other caller of the same patches.
            raise RuntimeError(
                f"Unmanaged client/api contains WPPConnect {pkg_version or 'unknown'}, "
                f"but WinZapp requires {expected}. Delete client/api/ and run "
                f"setup_api.py again to get a managed clone at the pinned tag."
            )
        print(
            f"[INFO] Unmanaged API snapshot already reports homologated version "
            f"{pkg_version}; skipping git checkout safely."
        )

    # Single restore point, deliberately outside every branch above: the clone,
    # the tag checkout (`git checkout -f` overwrites the patched files with
    # upstream's) and the plain "client/api/ is already here" path all need the
    # exact same thing done afterwards, and only the first two used to get it.
    _recover_upstream_package_json()
    _restore_custom_files(custom_contents)
    _merge_package_json_dependencies()

    print()
    print("[OK] WPPConnect Server ready at client/api/")
    print()

    # Platform-specific installations
    is_windows = sys.platform == "win32"

    # 1. Automating Node dependency installation and build
    print("[INFO] Automating Node.js dependency installation and compilation...")
    try:
        # Determine node/npm command
        # On Windows, check if portable node exists in client/node/node.exe
        node_bin = "node"
        npm_bin = "npm"
        if is_windows:
            win_node = os.path.join(ROOT_DIR, "client", "node", "node.exe")
            if os.path.isfile(win_node):
                # Try to locate npm CLI
                win_npm = os.path.join(ROOT_DIR, "client", "node", "node_modules", "npm", "bin", "npm-cli.js")
                if os.path.isfile(win_npm):
                    # BOTH halves or neither. node.exe is only ever reached
                    # *through* npm here, so adopting it while npm_bin stays
                    # the bare "npm" builds a toolchain that is portable in
                    # name only: _run() resolves "npm" through shutil.which()
                    # to the system npm.cmd, which launches the system Node.
                    # client/node/ with a good node.exe and an incomplete npm
                    # tree is a state already seen in the field — it is what
                    # node_download.py's "swap the fully extracted runtime"
                    # comment is about.
                    node_bin = win_node
                    npm_bin = win_npm
                    # A HEALTH PROBE MUST NEVER BE MORE FATAL THAN THE THING IT
                    # STANDS IN FOR. This one asks "can the portable npm run at
                    # all"; the real `npm install` two blocks below has no
                    # timeout and fails loudly and informatively if npm is
                    # genuinely broken. So a probe that does not answer in time
                    # is "unknown", not "unhealthy" — and certainly not a reason
                    # to abort the build.
                    #
                    # It was neither. At 10s, and with TimeoutExpired escaping
                    # into the outer handler, a cold `npm install --help` on a
                    # GitHub runner turned into
                    #
                    #   [ERROR] Node.js dependencies installation/build failed:
                    #   Command '[... npm-cli.js, install, --help]' timed out
                    #   after 10 seconds
                    #
                    # and no alpha was published (2026-09-07, run 34162896892),
                    # on a commit whose two predecessors had built fine — the
                    # signature of a threshold too close to the normal cost of
                    # the operation, not of a broken runtime.
                    #
                    # 120s because this prints a help page: anything that slow
                    # says something real about the machine, while ten seconds
                    # says only that npm was cold.
                    try:
                        npm_probe = subprocess.run(
                            [node_bin, npm_bin, "install", "--help"],
                            capture_output=True,
                            text=True,
                            timeout=120,
                            env=_npm_env(),
                        )
                    except subprocess.TimeoutExpired:
                        print(
                            "[WARNING] The portable npm health probe timed out. "
                            "Continuing with it anyway — the npm install below "
                            "will report the real problem if there is one."
                        )
                        npm_probe = None
                    if npm_probe is not None and npm_probe.returncode != 0:
                        system_node = shutil.which("node")
                        system_npm = shutil.which("npm.cmd") or shutil.which("npm")
                        if not system_node or not system_npm:
                            raise RuntimeError(
                                "Portable npm is unhealthy; reinstall the homologated "
                                "Node.js runtime before building WPPConnect"
                            )
                        print(
                            "[WARNING] Portable npm is unhealthy; using the system "
                            "Node.js runtime for this build."
                        )
                        node_bin = system_node
                        npm_bin = system_npm
                else:
                    print(
                        "[WARNING] client/node/node.exe is here but its npm tree "
                        "is not; using the system Node.js toolchain instead."
                    )

        if not npm_runs_under_portable_node(npm_bin):
            _gate_system_node(node_bin)

        # Run npm install
        print("[INFO] Running npm install...")
        if npm_runs_under_portable_node(npm_bin):
            _run([node_bin, npm_bin, "install", "--no-audit", "--no-fund", "--legacy-peer-deps"], cwd=CLIENT_API_DIR,
                 env=_npm_env())
        else:
            _run([npm_bin, "install", "--no-audit", "--no-fund", "--legacy-peer-deps"], cwd=CLIENT_API_DIR,
                 env=_npm_env())

        refresh_catalogue()

        # Apply the RangeError/memory-leak patch to @wppconnect-team/wppconnect decrypt.js by copying our modified file
        try:
            import shutil as _shutil
            custom_decrypt = os.path.join(CLIENT_API_DIR, "decrypt.js")
            decrypt_js_path = os.path.join(CLIENT_API_DIR, "node_modules", "@wppconnect-team", "wppconnect", "dist", "api", "helpers", "decrypt.js")
            if os.path.isfile(custom_decrypt):
                print("[INFO] Copying custom decrypt.js patch to node_modules...")
                # Ensure the destination directory exists (should exist due to npm install)
                os.makedirs(os.path.dirname(decrypt_js_path), exist_ok=True)
                _shutil.copy2(custom_decrypt, decrypt_js_path)
                print("[OK] Copied decrypt.js patch successfully.")
            else:
                print("[WARNING] Custom decrypt.js patch not found in client/api. Skipping patch.")
        except Exception as e:
            print(f"[WARNING] Failed to copy decrypt.js patch: {e}")

        # Slow down phone-number pairing-code rotation (WinZapp issue #8) —
        # see _patch_wppconnect_host_layer()'s docstring for the upstream bug.
        try:
            _patch_wppconnect_host_layer()
        except Exception as e:
            print(f"[WARNING] Failed to patch host.layer.js pairing-code rotation: {e}")

        # Status posting always reported success regardless of whether it
        # actually worked — see _patch_wppconnect_status_layer()'s docstring.
        try:
            _patch_wppconnect_status_layer()
        except Exception as e:
            print(f"[WARNING] Failed to patch status.layer.js posting-result reporting: {e}")

        # Failed video sends only ever logged opaque minified junk — see
        # _patch_wppconnect_sender_layer()'s docstring.
        try:
            _patch_wppconnect_sender_layer()
        except Exception as e:
            print(f"[WARNING] Failed to patch sender.layer.js sendFile error detail: {e}")

        # A CommonJS require() of the ESM-only `latest-version` package
        # crashes the whole server at startup on Node 20+ — see
        # _patch_wppconnect_welcome_layer()'s docstring.
        try:
            _patch_wppconnect_welcome_layer()
        except Exception as e:
            print(f"[WARNING] Failed to patch welcome.js latest-version ESM require: {e}")

        # A message to Meta AI failed before it was sent whenever the bot
        # profile had not loaded (issue #365) — see _patch_wa_js_bundle()'s
        # docstring.
        try:
            _patch_wa_js_bundle()
        except Exception as e:
            print(f"[WARNING] Failed to patch wppconnect-wa.js Meta AI persona id: {e}")

        try:
            _patch_chat_lookup_bundle()
        except Exception as e:
            print(f"[WARNING] Failed to patch wppconnect-wa.js chat lookup: {e}")

        try:
            _patch_newsletter_chat_bundle()
        except Exception as e:
            print(f"[WARNING] Failed to patch wppconnect-wa.js channel chat: {e}")

        try:
            _patch_meta_loader_bundle()
        except Exception as e:
            print(f"[WARNING] Failed to patch wppconnect-wa.js Meta loader: {e}")

        # A large account whose WhatsApp Web takes a little over 30 s to be
        # ready never connected (issue #414) — see _patch_wppconnect_browser()'s
        # docstring.
        try:
            _patch_wppconnect_browser()
        except Exception as e:
            print(f"[WARNING] Failed to patch browser.js injectApi readiness timeout: {e}")

        # Download Chromium (Puppeteer postinstall)
        print("[INFO] Downloading Chromium (Puppeteer)...")
        install_js = os.path.join(CLIENT_API_DIR, "node_modules", "puppeteer", "install.mjs")
        if os.path.isfile(install_js):
            _run([node_bin, install_js], cwd=CLIENT_API_DIR)
        else:
            print("[WARNING] puppeteer install.mjs not found. Attempting fallback browser download...")
            _run([npm_bin, "run", "postinstall"], cwd=CLIENT_API_DIR, env=_npm_env())

        # Run npm run build
        print("[INFO] Compiling WPPConnect Server...")
        if npm_bin.endswith("npm-cli.js"):
            _run([node_bin, npm_bin, "run", "build"], cwd=CLIENT_API_DIR, env=_npm_env())
        else:
            _run([npm_bin, "run", "build"], cwd=CLIENT_API_DIR, env=_npm_env())

        print("[OK] WPPConnect Server dependencies installed and built successfully.")

    except Exception as e:
        print(f"[ERROR] Node.js dependencies installation/build failed: {e}")
        print("Please resolve the error above or install manually by running:")
        print(f"  cd {CLIENT_API_DIR}")
        print("  npm install")
        print("  npm run build")
        # This used to only print the error and fall through: setup_api.py
        # exited 0 either way, so a failed/partial `npm run build` silently
        # left whatever dist/server.js already happened to be on disk (stale,
        # or from a much older checkout) in place. build.py only checks that
        # dist/server.js *exists*, not that it matches the current src/patches
        # — so that stale build got shipped in a release without any warning.
        # Failing loudly here is what actually surfaces the problem.
        sys.exit(1)

    # 2. Linux OS dependencies installation (Debian/Ubuntu)
    if not is_windows:
        print("\n[INFO] Detecting Linux OS and installing system dependencies for Chromium...")
        # Check if apt-get is available
        if shutil.which("apt-get"):
            # Check if running as root or has sudo
            try:
                getuid = os.getuid
            except AttributeError:
                getuid = lambda: -1
            is_root = getuid() == 0
            apt_cmd = ["apt-get", "update"]
            install_cmd = [
                "apt-get", "install", "-y", "--no-install-recommends",
                "ca-certificates", "fonts-liberation", "libasound2", "libatk-bridge2.0-0",
                "libatk1.0-0", "libc6", "libcairo2", "libcups2", "libdbus-1-3", "libdrm2", "libexpat1",
                "libfontconfig1", "libgbm1", "libglib2.0-0", "libgtk-3-0", "libnspr4",
                "libnss3", "libpango-1.0-0", "libpangocairo-1.0-0", "libstdc++6", "libx11-6",
                "libx11-xcb1", "libxcb1", "libxcomposite1", "libxcursor1", "libxdamage1",
                "libxext6", "libxfixes3", "libxi6", "libxkbcommon0", "libxrandr2", "libxrender1", "libxshmfence1", "libxss1",
                "libxtst6", "lsb-release", "xdg-utils", "wget"
            ]
            if not is_root:
                if shutil.which("sudo"):
                    print("[INFO] Requesting root privileges via sudo for apt-get...")
                    apt_cmd = ["sudo"] + apt_cmd
                    install_cmd = ["sudo", "env", "DEBIAN_FRONTEND=noninteractive"] + install_cmd
                else:
                    print("[WARNING] Not running as root and sudo is not available. Please install system dependencies manually:")
                    print("  apt-get update && apt-get install -y libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 libgbm1 libasound2 libpango-1.0-0 libpangocairo-1.0-0 libxshmfence1")
                    apt_cmd = None

            if apt_cmd:
                try:
                    # Set noninteractive environment variable
                    os.environ["DEBIAN_FRONTEND"] = "noninteractive"
                    print("[INFO] Updating package lists...")
                    subprocess.run(apt_cmd, check=True)
                    print("[INFO] Installing system libraries for Chrome/Puppeteer...")
                    subprocess.run(install_cmd, check=True)
                    print("[OK] Linux system dependencies for Chromium installed successfully!")
                except Exception as e:
                    print(f"[WARNING] Failed to automatically install system packages: {e}")
                    print("Please install them manually using:")
                    print("  sudo apt-get update && sudo apt-get install -y libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 libgbm1 libasound2 libpango-1.0-0 libpangocairo-1.0-0 libxshmfence1")
        else:
            print("[INFO] Package manager apt-get not found (non-Debian/Ubuntu system).")
            print("Please ensure your system has all required Chromium dependencies installed:")
            print("https://pptr.dev/troubleshooting#chrome-headless-doesnt-launch-on-unix")


if __name__ == "__main__":
    main()
