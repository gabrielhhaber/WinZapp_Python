"""An update installed on exit says how it ended (issue #769): the app stays
closed, so a message box the screen reader reads at once tells whether it was
installed, instead of people guessing when they may open WinZapp again.

The box is shown by the updater's native guardian (``winzapp_update_guard.exe
notice <file>``), never by a hidden PowerShell with -EncodedCommand, which
antivirus engines report as a trojan (issue #968). Only text and files in
tmp_path here: no program is started and no box is shown."""

import updater
from core.update_exit_notice import (ExitNotice, ExitTexts, exit_notice, indented,
                                     notice_file_text, notice_lines)
from core.update_guard_process import GUARD_EXE
from core.update_install_guard import guard_paths
from core.update_recovery import build_guarded_waiter
from update_relaunch import build_relaunch_waiter_script

EXE = r"C:\WinZapp\WinZapp.exe"
GUARD = "C:\\Temp\\winzapp_upd_x_guard\\" + GUARD_EXE


class _Words:
    def t(self, key):
        return {"update_on_exit_notice_title": "Atualização do WinZapp",
                "update_on_exit_installed": "A versão {version} foi instalada.",
                "update_on_exit_not_installed": "A versão {version} não foi instalada."}[key]


def test_the_notices_are_in_the_users_language_with_the_version():
    texts = exit_notice(_Words(), "2.5.1")
    assert texts == ExitTexts("Atualização do WinZapp", "A versão 2.5.1 foi instalada.",
                              "A versão 2.5.1 não foi instalada.")


def test_the_file_holds_the_kind_the_title_and_the_text_one_per_line():
    assert notice_file_text("Título", "Já pode abrir") == "information\nTítulo\nJá pode abrir\n"
    text = notice_file_text("T", "a\r\nb;Remove-Item x" + "z" * 900, failed=True)
    kind, title, message, end = text.split("\n")
    assert (kind, title, end) == ("warning", "T", "")
    assert "\r" not in message and message.startswith("a  b;Remove-Item x")
    assert len(message) == 400                                    # cut to fit a message box


def test_the_waiter_lines_start_the_guardian_and_drop_the_other_file(tmp_path):
    base = str(tmp_path / "handoff")
    texts = ExitTexts("Atualização", "Instalada: d'água ‘ok’", "Não instalada")
    notice = notice_lines(texts, GUARD, base)
    installed, not_installed = base + ".installed.txt", base + ".not_installed.txt"
    with open(installed, encoding="utf-8") as stream:
        assert stream.read() == "information\nAtualização\nInstalada: d'água ‘ok’\n"
    with open(not_installed, encoding="utf-8") as stream:
        assert stream.read() == "warning\nAtualização\nNão instalada\n"
    assert notice.installed == (f'start "" "{GUARD}" notice "{installed}"\n'
                                f'del "{not_installed}" >NUL 2>&1\n')
    assert notice.not_installed == (f'start "" "{GUARD}" notice "{not_installed}"\n'
                                    f'del "{installed}" >NUL 2>&1\n')
    for line in notice:
        assert line.isascii()                                     # the batch stays ASCII
        assert "powershell" not in line.lower() and "EncodedCommand" not in line


def test_indented_indents_every_line():
    assert indented("a\nb\n", "    ") == "    a\n    b\n"
    assert indented("", "    ") == ""


NOTICE = ExitNotice("NOTICE-INSTALLED\n", "NOTICE-NOT-INSTALLED\n")


def test_the_installer_script_itself_never_shows_a_notice():
    for guarded in (False, True):
        extra = (dict(relaunch_handoff="handoff", install_guard=guard_paths("root", "a" * 32),
                      result_path="result.marker", run_id="b" * 32) if guarded else {})
        script = updater._build_installer_script(
            "stage", "install", EXE, "log", "failed.marker", 111, 6300,
            extra_pids=[222], relaunch_app=False, **extra)
        assert "notice" not in script.lower() and "powershell" not in script.lower()


def test_the_guarded_waiter_says_installed_only_on_success():
    waiter = build_guarded_waiter(1, EXE, "log", "handoff", 5, 0, "done.txt", GUARD_EXE,
                                  "note.txt", relaunch=False, notice=NOTICE)
    block = waiter[waiter.index(":RELAUNCH_CONFIRMED"):waiter.index(":RECOVERY")]
    assert 'findstr /x /c:"success" "done.txt"' in block
    assert block.index("NOTICE-INSTALLED") < block.index(") else (") < block.index("NOTICE-NOT-INSTALLED")
    assert "NOTICE" not in waiter[waiter.index(":RECOVERY"):]       # the recovery note says it
    same = build_relaunch_waiter_script(1, EXE, "log", "handoff", completion_path="done.txt",
                                        installer_image=GUARD_EXE, recovery_path="note.txt",
                                        relaunch=False, notice=NOTICE)
    assert "NOTICE-INSTALLED" in same


def test_a_waiter_that_relaunches_or_has_no_notice_is_unchanged():
    plain = build_guarded_waiter(1, EXE, "log", "handoff", 5, 0, "done.txt", GUARD_EXE,
                                 "note.txt", relaunch=False)
    assert build_guarded_waiter(1, EXE, "log", "handoff", 5, 0, "done.txt", GUARD_EXE,
                                "note.txt", relaunch=False, notice=None) == plain
    relaunching = build_guarded_waiter(1, EXE, "log", "handoff", 5, 0, "done.txt",
                                       GUARD_EXE, "note.txt", notice=NOTICE)
    assert "NOTICE" not in relaunching
