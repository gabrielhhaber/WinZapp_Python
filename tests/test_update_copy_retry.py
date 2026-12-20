"""A sharing violation during the update copy is retried for about a minute.

Issue #1282: one 5 s retry gave up on lib\\bass.dll and left a mixed install.
"""

import updater


def _script():
    return updater._build_installer_script(
        r"C:\T\ext\WinZapp", r"C:\WinZapp", r"C:\WinZapp\WinZapp.exe",
        r"C:\L\update_install.log", r"C:\WinZapp\update_failed.marker",
        pid=4242, api_port=6300,
    )


def test_copy_is_retried_many_times_with_a_wait_between():
    s = _script()
    assert "for /L %%R in (1,1,12) do if errorlevel 4 (" in s
    loop = s.split("for /L %%R", 1)[1].split(")\n", 1)[0]
    assert "timeout /t 5" in loop and "xcopy /E" in loop


def test_the_holders_of_bass_dll_are_logged_before_each_retry():
    s = _script()
    assert 'tasklist /M bass.dll >> "C:\\L\\update_install.log" 2>&1' in s
    assert s.index("tasklist /M bass.dll") < s.index("xcopy FAILED")


def test_failure_is_still_declared_after_the_retries():
    s = _script()
    assert s.index("for /L %%R") < s.index("xcopy exit code:") < s.index("xcopy FAILED")
