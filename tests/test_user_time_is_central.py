"""Text people read never builds a date or a clock time with a pattern of its own.

core/locale_format.py (moment_text) follows the Windows Regional format. A log
line, a file name or an export format may keep a fixed pattern, so only the
dialogs and the status bar are scanned, and only for the patterns that are
always a mistake in text shown to the user.
"""

import re
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "client"
SCANNED = [CLIENT / "ui" / "dialogs", CLIENT / "core" / "status_bar.py"]
# A literal pattern handed to strftime: ("%x"), ('%H:%M'), ("%Y-%m-%d %H:%M").
LITERAL = re.compile(r"""strftime\(\s*f?["']""")


def _files():
    for entry in SCANNED:
        yield from ([entry] if entry.is_file() else sorted(entry.rglob("*.py")))


def test_no_dialog_or_status_bar_text_uses_a_literal_time_pattern():
    offenders = []
    for path in _files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if LITERAL.search(line) and "# fixed pattern:" not in line:
                offenders.append(f"{path.name}:{number}")
    assert not offenders, (
        "Show the time through core.locale_format.moment_text, or mark a technical "
        "pattern with '# fixed pattern: <why>': " + ", ".join(offenders))
