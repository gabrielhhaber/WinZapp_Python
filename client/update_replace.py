"""A downloaded WinZapp update that waits is replaced by a newer release.

Two things leave a verified package waiting: Settings > General > "install
updates when I exit" (`_staged_update`, update_on_exit.py) and "Install later"
or the notify-only choice of "after the download" (`_pending_install`,
update_background.py). While one waits, UpdateChecker keeps checking the
selected channel; a newer eligible release is downloaded, signature-checked and
extracted by the same download_update_package() as every other path (release
integrity unchanged, docs/traps/release-integrity.md), and only a package that
passed every check takes the old one's place. A failed download or check keeps
the last verified package. The user is never asked anything and no install
starts: the package installs when the user exits or chooses
Help > "Install downloaded update", as before.

Also here: the "after the download" preference (Settings > General), read by
update_background.py.
"""

import logging
import threading

import wx

import pending_install
from update_package import discard_package, download_update_package

SETTING = "update_ready_action"
ACTION_NOTIFY = "notify"
ACTION_ASK = "ask"
ACTIONS = (ACTION_NOTIFY, ACTION_ASK)


def ready_action(settings) -> str:
    """What a finished background download does: "ask" (the install question,
    the long-standing behaviour) or "notify" (say it is ready and leave it for
    Help > "Install downloaded update"). Anything else is "ask"."""
    try:
        value = settings.get("general", {}).get(SETTING, ACTION_ASK)
    except Exception:
        return ACTION_ASK
    return value if value in ACTIONS else ACTION_ASK


def is_replacement(remote_version: str, held_version: str, is_newer) -> bool:
    """Only a release newer than the waiting package replaces it: the same or
    an older one (a channel switched down) leaves it alone."""
    return bool(remote_version and held_version and is_newer(remote_version, held_version))


class ReplaceReadyUpdateMixin:
    """UpdateChecker's replacement of the package that waits."""

    _replacing_version = ""

    def _ready_package(self):
        """(slot, args, extract_dir) of the package waiting, or None. The slot
        is the attribute that holds it."""
        for slot in ("_staged_update", "_pending_install"):
            held = getattr(self, slot, None)
            if held:
                return slot, held[0], held[1]
        return None

    def _ready_update_version(self) -> str:
        held = self._ready_package()
        return held[1][0] if held else ""

    def _may_replace_ready_update(self) -> bool:
        """A check may look for a newer release only while a verified package
        waits and no replacement is already downloading."""
        return bool(self._ready_package()) and not self._replacing_version \
            and not getattr(self, "_install_pending", False)

    def _replace_ready_update(self, new_version, zip_url, sha256sums_url="",
                              signature_url="", is_alpha=False) -> None:
        """Download the newer release beside the one that waits."""
        self._replacing_version = new_version
        logging.info("Auto-updater: a newer update, %s, replaces the downloaded one.",
                     new_version)
        args = (new_version, zip_url, sha256sums_url, signature_url, is_alpha)
        threading.Thread(target=self._replace_worker, args=(args,), daemon=True,
                         name="winzapp-update-replace").start()

    def _say_replacement_downloading(self, version: str) -> None:
        """A check the user asked for while a newer release is being fetched to
        replace the one that waits (issue #1081): name it, instead of only
        repeating that the older package is ready."""
        mw = self._mw
        mw.output(mw.i18n.t("update_replacing_notice").format(version=version),
                  interrupt=True)

    def _replace_worker(self, args) -> None:
        mw = self._mw
        try:
            package = download_update_package(
                *args[1:4], args[0], args[4], mw.i18n,
                is_cancelled=lambda: bool(getattr(mw, "_shutting_down", False)),
            )
        except Exception:
            logging.exception("Auto-updater: downloading the replacement update failed; "
                              "keeping the last verified package")
            self._replacing_version = ""
            return
        if package.cancelled or package.error:
            if package.error:
                logging.warning("Auto-updater: the replacement update failed (%s); "
                                "keeping the last verified package", package.error)
            self._replacing_version = ""
            return
        wx.CallAfter(self._finish_replace, args, package.extract_dir)

    def _finish_replace(self, args, extract_dir: str) -> None:
        """Main thread: swap in the verified replacement."""
        self._replacing_version = ""
        held = self._ready_package()
        if (held is None or getattr(self, "_install_pending", False)
                or getattr(self._mw, "_shutting_down", False)):
            # The old package installed (or the app is quitting) meanwhile.
            discard_package(extract_dir)
            return
        slot, old_args, old_dir = held
        setattr(self, slot, (args, extract_dir))
        self._background_version = args[0]
        if old_dir and old_dir != extract_dir:
            discard_package(old_dir)
        self._claim_prompt(args[0])   # the same process: refreshes the claim's version
        mw = self._mw
        if slot == "_staged_update":
            text = mw.i18n.t("update_on_exit_ready").format(version=args[0])
        else:
            text = pending_install.ready_text(mw, args[0])
        mw.output(text, interrupt=False)
        pending_install.refresh_menu(mw)
