"""Linux layer test configuration.

Accepts --run-wx-gui for parity with WinZapp's suite and
tests/test_no_desktop_visible_windows.py; these tests never open a window.
"""


def pytest_addoption(parser):
    parser.addoption(
        "--run-wx-gui",
        action="store_true",
        default=False,
        help="accepted for parity with WinZapp's suite; no effect here",
    )
