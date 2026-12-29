"""Exit must never depend on the optional update-on-exit implementation.

Defensive coverage: today's UpdateChecker has the ``install_staged_on_exit()``
hook (UpdateOnExitMixin), but a checker without it must fall through to the
normal quit path instead of raising AttributeError before WinZapp exits.
"""

from unittest.mock import Mock

from core.recording_state import RECORDING_PANELS
from main import MainWindow


def _window():
    """A window with nothing the exit would have to ask about."""
    return Mock(message_queue=None, _exit_question_open=None,
                **dict.fromkeys(RECORDING_PANELS))


def test_exit_without_update_on_exit_support_calls_real_exit():
    stub = _window()
    stub._update_checker = object()  # Deliberately has no install_staged_on_exit().
    stub.global_dir = None
    stub.account_id = None

    MainWindow.quit_all_accounts(stub)

    stub.real_exit.assert_called_once_with()


def test_update_on_exit_hook_can_take_over_exit_when_present():
    stub = _window()
    stub.global_dir = None      # no other account to ask
    stub._update_checker = Mock()
    stub._update_checker.install_staged_on_exit.return_value = True

    MainWindow.quit_all_accounts(stub)

    stub._update_checker.install_staged_on_exit.assert_called_once_with()
    stub.real_exit.assert_not_called()
