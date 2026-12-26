"""The program core (WinZapp.exe and _internal) is replaced in one step.

The two only work as a pair: WinZapp.exe carries the Python modules and
_internal the compiled extensions they load. The update used to copy them with
everything else, in one xcopy that stops at the first file it cannot write.
xcopy writes the files of the root first and the folders in the volume's order,
where "_internal" comes after "lib" and "neonize_bridge", so one busy
lib\\bass.dll (issue #1282) left the new WinZapp.exe over the old _internal.
WinZapp then ended at its first import ("The _imaging extension was built for
another version of Pillow or PIL", core 12.3.0 and Pillow 13.0.0), before any
code that could explain it.

Now the script:
  1. stages the new pair beside the installed one (nothing in use is touched;
     a failure here ends the update with the installation as it was);
  2. holds the pair out of the source tree, so the xcopy of the other files
     cannot write it;
  3. only when that xcopy worked, renames the old pair away and the new one in.
     Renaming a folder is all or nothing, so no mixed _internal can exist, and
     a swap that cannot finish puts the old pair back.

Every function returns script text; nothing runs here. The paths are already
console-safe (updater._console_safe_path).
"""

#: Tries, 5 s apart, to rename the folders: an antivirus may still be reading
#: the files just written (the same patience as the copy's own retry).
SWAP_TRIES = 12

_NEW = ".new"


def _held(source_dir):
    """Beside source_dir, not inside: xcopy walks that tree recursively."""
    return source_dir.rstrip("\\/") + ".core.winzapp-held"


def _discard_staged(install_dir, indent=""):
    return (f'{indent}if exist "{install_dir}\\_internal{_NEW}" rmdir /S /Q "{install_dir}\\_internal{_NEW}" >NUL 2>&1\n'
            f'{indent}if exist "{install_dir}\\WinZapp.exe{_NEW}" del /F /Q "{install_dir}\\WinZapp.exe{_NEW}" >NUL 2>&1\n')


def _discard_replaced(install_dir):
    """What an update replaced. Only while the installed pair is there: with
    _internal missing, the renamed copy is the only one left."""
    return (f'if exist "{install_dir}\\_internal" if exist "{install_dir}\\WinZapp.exe" (\n'
            f'    for /D %%D in ("{install_dir}\\_internal.old*") do rmdir /S /Q "%%~fD" >NUL 2>&1\n'
            f'    for %%F in ("{install_dir}\\WinZapp.exe.old*") do del /F /Q "%%~fF" >NUL 2>&1\n'
            ")\n")


def stage_lines(source_dir, install_dir, log_path):
    """Steps 1 and 2. Any failure goes to :CORE_STAGE_FAILED."""
    held = _held(source_dir)
    return (
        # A suffix of this run: an older leftover that cannot be deleted must
        # not take the name the rename needs.
        "set WZ_OLD=.old!RANDOM!!RANDOM!\n"
        f'>> "{log_path}" echo [stage] staging the program core %TIME%\n'
        + _discard_replaced(install_dir) +
        # /MIR: a folder an interrupted update left is brought to exactly this
        # package. robocopy's own retry waits for a busy file; its exit codes
        # below 8 are successes.
        f'robocopy "{source_dir}\\_internal" "{install_dir}\\_internal{_NEW}" /MIR /R:12 /W:5 /NFL /NDL /NP >> "{log_path}" 2>&1\n'
        "if errorlevel 8 goto CORE_STAGE_FAILED\n"
        f'copy /B /Y "{source_dir}\\WinZapp.exe" "{install_dir}\\WinZapp.exe{_NEW}" >> "{log_path}" 2>&1\n'
        "if errorlevel 1 goto CORE_STAGE_FAILED\n"
        f'if not exist "{held}" mkdir "{held}" >> "{log_path}" 2>&1\n'
        f'move /Y "{source_dir}\\_internal" "{held}\\_internal" >> "{log_path}" 2>&1\n'
        "if errorlevel 1 goto CORE_STAGE_FAILED\n"
        f'move /Y "{source_dir}\\WinZapp.exe" "{held}\\WinZapp.exe" >> "{log_path}" 2>&1\n'
        "if errorlevel 1 goto CORE_STAGE_FAILED\n"
    )


def restore_source_lines(source_dir):
    """Give the package its pair back, as the held node.exe is given back."""
    held = _held(source_dir)
    return (
        f'if exist "{held}\\_internal" move /Y "{held}\\_internal" "{source_dir}\\_internal" >NUL 2>&1\n'
        f'if exist "{held}\\WinZapp.exe" move /Y "{held}\\WinZapp.exe" "{source_dir}\\WinZapp.exe" >NUL 2>&1\n'
        f'if exist "{held}" rmdir "{held}" >NUL 2>&1\n'
    )


def swap_lines(install_dir, log_path):
    """Step 3. Needs XCOPY_RESULT; sets it to CORE when the swap failed, for
    the verdict that follows."""
    new_internal = f"{install_dir}\\_internal{_NEW}"
    internal = f"{install_dir}\\_internal"
    new_exe = f"{install_dir}\\WinZapp.exe{_NEW}"
    exe = f"{install_dir}\\WinZapp.exe"
    return (
        'if not "!XCOPY_RESULT!"=="0" goto CORE_SWAP_END\n'
        f'>> "{log_path}" echo [stage] replacing the program core %TIME%\n'
        "set /a CORE_TRIES=0\n"
        ":SWAP_CORE\n"
        # Each line does what is still missing, so a repeat resumes.
        f'if exist "{new_internal}" if exist "{internal}" ren "{internal}" "_internal!WZ_OLD!" >> "{log_path}" 2>&1\n'
        f'if exist "{new_internal}" if not exist "{internal}" ren "{new_internal}" "_internal" >> "{log_path}" 2>&1\n'
        f'if not exist "{new_internal}" if exist "{new_exe}" if exist "{exe}" ren "{exe}" "WinZapp.exe!WZ_OLD!" >> "{log_path}" 2>&1\n'
        f'if not exist "{new_internal}" if exist "{new_exe}" if not exist "{exe}" ren "{new_exe}" "WinZapp.exe" >> "{log_path}" 2>&1\n'
        f'if not exist "{new_internal}" if not exist "{new_exe}" goto CORE_SWAP_END\n'
        "set /a CORE_TRIES+=1\n"
        f"if !CORE_TRIES! GEQ {SWAP_TRIES} goto CORE_SWAP_FAILED\n"
        f'>> "{log_path}" echo the program core is in use - retry !CORE_TRIES! of {SWAP_TRIES} in 5s\n'
        "timeout /t 5 /nobreak >NUL\n"
        "goto SWAP_CORE\n"
        ":CORE_SWAP_FAILED\n"
        f'>> "{log_path}" echo the program core could not be replaced - putting the previous one back\n'
        f'if not exist "{exe}" if exist "{exe}!WZ_OLD!" ren "{exe}!WZ_OLD!" "WinZapp.exe" >> "{log_path}" 2>&1\n'
        # Only when the new folder is the one in place is there one to undo.
        f'if exist "{internal}!WZ_OLD!" if exist "{internal}" ren "{internal}" "_internal{_NEW}" >> "{log_path}" 2>&1\n'
        f'if not exist "{internal}" if exist "{internal}!WZ_OLD!" ren "{internal}!WZ_OLD!" "_internal" >> "{log_path}" 2>&1\n'
        "set XCOPY_RESULT=CORE\n"
        ":CORE_SWAP_END\n"
    )


def failure_lines(install_dir, indent=""):
    """For the verdict's failure branch: the staged pair was not used."""
    return _discard_staged(install_dir, indent)


def cleanup_replaced_lines(install_dir):
    """After success; a leftover still in use goes with the next update."""
    return _discard_replaced(install_dir)


def stage_failed_label(source_dir, install_dir, log_path, marker_path, ending):
    """:CORE_STAGE_FAILED. Nothing of the installation was written, so the
    caller's *ending* reports "unchanged" and WinZapp may open again."""
    return (
        ":CORE_STAGE_FAILED\n"
        f'>> "{log_path}" echo the program core could not be staged - the installation was not changed\n'
        f'echo update failed: the new program files could not be prepared > "{marker_path}"\n'
        + restore_source_lines(source_dir) + _discard_staged(install_dir) + ending
    )
