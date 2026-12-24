"""Prepare the guardian and waiter before granting the batch permission."""
import logging
import os
import tempfile
import uuid

from core.update_file_lease import package_lock_path
from core.update_guard_process import GUARD_EXE, launcher_script, stage_guard
from core.update_install_guard import await_ready, guard_paths, write_signal
from core.update_recovery import write_recovery_note
from core.update_guard_diagnostics import diagnostic_summary
from core.update_exit_notice import notice_lines


def prepare_guard(global_dir, token, guard_source):
    """The guarded install's paths, or None when there is no guardian program
    (update_guard_process.find_guard). The caller must then refuse: without it
    another account could open WinZapp in the middle of the copy, a dead
    installer would leave no receipt, and an install on exit would say
    nothing."""
    if guard_source is None:
        logging.error("Auto-updater: %s is in neither the install nor the package; "
                      "not installing", GUARD_EXE)
        return None
    if global_dir and token:
        import update_coord
        return update_coord.arm_installer_guard(global_dir, token)
    return guard_paths(tempfile.gettempdir(), uuid.uuid4().hex)


def _console_path(path, console_safe):
    return os.path.join(console_safe(os.path.dirname(path)), os.path.basename(path))


def launch_guarded(batch, paths, package_root, handoff, exe, log, parent_pid,
                   needs_admin, write_batch, run_elevated, popen, start_waiter,
                   environment, recovery_text="", relaunch=True, exit_notice=None,
                   guard_source=None, console_safe=lambda path: path):
    """False is safe: until a commit receipt exists, no install writes occur.

    *exit_notice* is core/update_exit_notice.ExitTexts; *console_safe* is
    updater._console_safe_path, applied to every directory a batch carries."""
    launcher = batch[:-4] + "_launch.bat"
    phase = "recovery_note"
    try:
        recovery_path = handoff + ".recovery.txt"
        write_recovery_note(recovery_path, recovery_text, os.path.dirname(exe), log)
        phase = "guardian_copy"
        if guard_source is None:
            raise OSError("installer guardian missing")
        guard_exe = _console_path(stage_guard(guard_source, batch), console_safe)
        notice = None
        if exit_notice is not None:
            phase = "exit_notice"
            notice = notice_lines(exit_notice, guard_exe, handoff)
        phase = "launcher_script"
        lease = package_lock_path(package_root) if package_root else ""
        text = launcher_script(guard_exe, _console_path(batch, console_safe),
                               {key: _console_path(paths[key], console_safe)
                                for key in ("lock", "ready", "diagnostic")},
                               _console_path(lease, console_safe) if lease else "")
        if not write_batch(launcher, text):
            raise OSError("installer launcher could not be prepared")
        phase = "spawn"
        if needs_admin:
            launched, pid = run_elevated(launcher)
            if not launched:
                paths["error"] = "update_uac_declined"
                raise OSError("installer launch declined or failed")
        else:
            import subprocess
            proc = popen(["cmd.exe", "/c", launcher],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                         env=environment)
            pid = proc.pid
        def before_commit(guardian_pid):
            nonlocal phase
            phase = "owner_transfer"
            if getattr(paths, "owner_root", None):
                import update_coord
                update_coord.transfer_installer_guard(paths.owner_root, paths.owner_token,
                                                       guardian_pid)
            phase = "waiter"
            # Only said when false, so a waiter stub that predates the option
            # keeps its signature.
            extra = {} if relaunch else {"relaunch": False}
            if notice is not None:
                extra["notice"] = notice
            ready = start_waiter(
                batch, guardian_pid, exe, log, handoff, write_batch,
                parent_pid=parent_pid, completion_path=paths["done"],
                installer_image=GUARD_EXE, recovery_path=recovery_path, **extra)
            if ready:
                phase = "grant_verify"
            return ready
        phase = "ready_wait"
        if not pid or not await_ready(paths, before_commit=before_commit):
            raise OSError("installer guardian not ready before grant")
        return True  # Nothing fallible after a possibly-consumed commit.
    except Exception as exc:
        # A failed/ambiguous atomic commit must never be revoked.
        from core.update_install_guard import read_signal
        if read_signal(paths["commit"]) == "commit":
            return True
        try:
            logging.error("Auto-updater: installer preparation failed at %s (%s); guardian=%s",
                          phase, type(exc).__name__, diagnostic_summary(paths["diagnostic"]))
        except Exception:
            pass  # Neither a broken diagnostic nor a log sink may grant installation.
        try:
            write_signal(paths["abort"], "abort")
        except OSError:
            pass
        return False
