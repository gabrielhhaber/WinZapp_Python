"""The automatic options of the Online AI page.

Transcribing and describing received messages on arrival (one checklist),
which conversations that reaches, how old a message may be, and the daily
ceiling, whose label also says what was spent today. They were six controls in
a window behind a button; the settings are the same, now on the page itself.

``RowSwitch`` keeps the old ``page.auto_transcribe`` / ``page.auto_describe``
face (``GetValue``/``SetValue``) over one row of the checklist, which the
Transcription page and the tests still use.
"""

#: (row key, i18n key of its sentence), in listed order.
ROWS = (
    ("transcribe", "ai_auto_transcribe"),
    ("describe", "ai_auto_describe"),
)


def window_title(label: str) -> str:
    return label.replace("&", "").rstrip(".… ").strip()


def checked_rows(config) -> list:
    """The rows that are on, from the AI configuration."""
    return [key for key, _text in ROWS if config.get(f"auto_{key}")]


def newly_checked(before, after) -> list:
    """The rows `after` turned on, in listed order."""
    return [key for key, _text in ROWS if key in after and key not in before]


class RowSwitch:
    """One row of a ChecklistCtrl, read and written like a check box."""

    def __init__(self, checklist, key):
        self._checklist = checklist
        self._key = key

    def GetValue(self) -> bool:
        return self._key in self._checklist.get_checked()

    def SetValue(self, value) -> None:
        checked = set(self._checklist.get_checked())
        checked.add(self._key) if value else checked.discard(self._key)
        self._checklist.set_checked(checked)
