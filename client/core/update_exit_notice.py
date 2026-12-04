"""The notice an update installed on exit shows when it ends (issue #769).

With "install updates when I exit WinZapp" (update_on_exit.py) the app stays
closed after the install, so nothing said whether it finished: people waited
and guessed before opening WinZapp again. The installer now ends by showing a
Windows message box, in the user's language, saying whether the update was
installed. A message box, not a toast: it takes the focus, so NVDA reads it at
once, and it stays until it is closed.

The box is shown by the updater's own guardian program
(``winzapp_update_guard.exe notice <file>``, installer/update_guard.c), the
copy the guarded install already put in %TEMP%. The text travels in a UTF-8
file, so the batch stays ASCII whatever the language. It used to be a hidden
PowerShell started with ``-ExecutionPolicy Bypass -EncodedCommand``, which
antivirus engines report as a trojan (issue #968). `start` lets the waiter go
on (cleanup, self-delete) while the box waits for the user.
"""
from typing import NamedTuple

#: a longer text is cut: a message box is not the place for more
MAX_TEXT = 400


class ExitTexts(NamedTuple):
    """What the two notices say, in the user's language."""
    title: str
    installed: str
    not_installed: str


class ExitNotice(NamedTuple):
    """Batch lines (each ending in a newline) for each ending."""
    installed: str
    not_installed: str


def _clean(text) -> str:
    return "".join(ch if ch >= " " else " " for ch in str(text or ""))[:MAX_TEXT]


def notice_file_text(title, text, *, failed=False) -> str:
    """What ``update_guard notice`` reads: the kind, the title and the text."""
    return "\n".join(("warning" if failed else "information", _clean(title), _clean(text))) + "\n"


def exit_notice(i18n, version) -> ExitTexts:
    """The two notices of an install on exit of *version*, in the user's language."""
    return ExitTexts(
        i18n.t("update_on_exit_notice_title"),
        i18n.t("update_on_exit_installed").format(version=version),
        i18n.t("update_on_exit_not_installed").format(version=version),
    )


def notice_lines(texts, guard_exe, base_path) -> ExitNotice:
    """Write both notices beside *base_path* and return the waiter's lines.

    Every path is console-safe already. The line that shows one notice
    deletes the other's file; the guardian deletes the one it shows."""
    installed = base_path + ".installed.txt"
    not_installed = base_path + ".not_installed.txt"
    for path, text, failed in ((installed, texts.installed, False),
                               (not_installed, texts.not_installed, True)):
        with open(path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(notice_file_text(texts.title, text, failed=failed))

    def line(shown, other):
        return (f'start "" "{guard_exe}" notice "{shown}"\n'
                f'del "{other}" >NUL 2>&1\n')
    return ExitNotice(line(installed, not_installed), line(not_installed, installed))


def indented(lines, indent) -> str:
    """Every line of *lines* under a batch block's indentation."""
    return "".join(indent + line.lstrip() + "\n" for line in (lines or "").splitlines())
