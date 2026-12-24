"""The guardian around the batch installer: a small native program.

The batch runs inside a kill-on-close Job Object from its first instruction.
If the guardian dies, its batch AND xcopy children die with it; a lock
released by a dead guardian therefore cannot leave an orphan copy writing the
install. Relaunch is always performed by the application-created, outside
waiter.

The guardian is ``winzapp_update_guard.exe`` (installer/update_guard.c),
built next to uninstall.exe and shipped at the root of the install. It used
to be a PowerShell script in %TEMP%, started with ``-ExecutionPolicy Bypass``,
that compiled C# with Add-Type to create cmd.exe suspended and resume it in
the job: antivirus engines took that for a trojan at run time (issue #968,
"repeated Windows Defender alerts after an alpha update"). The program is
copied out of the install folder before it runs, because the install it
guards overwrites that folder.
"""
import os
import shutil

#: The program's name, in the install and in tasklist (the waiter's check).
GUARD_EXE = "winzapp_update_guard.exe"

#: Characters a batch line cannot carry inside double quotes.
_UNSAFE = ('%', '!', '"', '\r', '\n', '\x00')


def bundled_guard(base_dir=None):
    """The guardian shipped with this WinZapp, or None when it has none
    (a source run, or a build made without gcc)."""
    if base_dir is None:
        from app_paths import resource_path
        path = resource_path(GUARD_EXE)
    else:
        path = os.path.join(base_dir, GUARD_EXE)
    return path if os.path.isfile(path) else None


def find_guard(extracted_dir):
    """The guardian to install *extracted_dir* with: this WinZapp's own, or the
    one the verified package brings when the installed copy is gone (removed by
    an antivirus) or never existed (a onefile build). None when neither does:
    the caller must then refuse. Without the guardian another account could
    open WinZapp in the middle of the copy, a dead installer would leave no
    receipt, and an install on exit would say nothing."""
    return (bundled_guard() or bundled_guard(os.path.join(extracted_dir, "WinZapp"))
            or bundled_guard(extracted_dir))


def stage_guard(source, batch_path):
    """Copy the guardian beside the batch, in a folder of its own so its
    image name stays GUARD_EXE. Returns the copy's path."""
    folder = batch_path[:-4] + "_guard"
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, GUARD_EXE)
    shutil.copyfile(source, target)
    return target


def _checked(path):
    if not path or any(c in path for c in _UNSAFE):
        raise ValueError("path cannot be represented safely in batch")
    return path


def launcher_script(guard_exe, batch_path, paths, package_lease=""):
    """The batch that starts the guardian; every path already console-safe.
    Its exit code is the guardian's, which is the installer batch's."""
    args = [guard_exe, batch_path, paths["lock"], paths["ready"], paths["diagnostic"]]
    if package_lease:
        args.append(package_lease)
    exe, batch, *rest = (_checked(path) for path in args)
    return (
        "@echo off\nsetlocal DisableDelayedExpansion\n"
        f'"{exe}" guard "{batch}" ' + " ".join(f'"{path}"' for path in rest)
        + "\nexit /b %ERRORLEVEL%\n"
    )
