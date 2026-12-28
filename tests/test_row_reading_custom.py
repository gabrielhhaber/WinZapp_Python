"""A saved five-part reading order (Settings > Accessibility > Spoken content)
wins over the reading profile when a message-list row is composed.

Pure: the parts dict is what MessageRenderingMixin._render_message_line()
gathers, and compose_row_line() joins it. The wiring (the saved order is read
and passed) is checked against the mixin source, as tests/test_important_info.py
does for the menu.
"""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client"))

from ui.conversation_panel import row_order as ro  # noqa: E402
from ui.conversation_panel.row_punctuation import PAUSE_OPTIONS  # noqa: E402
from ui.conversation_panel.row_reading import DEFAULT, compose_row_line as _compose  # noqa: E402


def compose_row_line(*args, **kwargs):
    """The rows with every optional pause checked; the default rows are in
    tests/test_row_pauses.py."""
    return _compose(*args, pauses=frozenset(PAUSE_OPTIONS), **kwargs)


def parts(**over):
    base = {"body": "hola", "sender": "Ana", "replying_to": "",
            "hide_sender": False, "system": False, "time": "12:11", "status": "Leído"}
    base.update(over)
    return base


def test_custom_order_places_the_five_parts():
    order = (ro.TIME, ro.MESSAGE, ro.SENDER, ro.REPLY, ro.STATUS)
    assert compose_row_line(parts(), custom_order=order) == "12:11, hola. Ana, Leído."


def test_name_then_message_keeps_the_colon():
    order = (ro.SENDER, ro.REPLY, ro.MESSAGE, ro.TIME, ro.STATUS)
    assert compose_row_line(parts(replying_to="resp. a Luis"), custom_order=order) == (
        "Ana, resp. a Luis: hola. 12:11, Leído.")


def test_message_first_then_everything():
    order = (ro.MESSAGE, ro.SENDER, ro.REPLY, ro.TIME, ro.STATUS)
    assert compose_row_line(parts(replying_to="resp. a Luis"), custom_order=order) == (
        "hola. Ana, resp. a Luis, 12:11, Leído.")


def test_hidden_sender_drops_the_name_part():
    order = (ro.SENDER, ro.MESSAGE, ro.REPLY, ro.TIME, ro.STATUS)
    assert compose_row_line(parts(hide_sender=True), custom_order=order) == "hola. 12:11, Leído."


def test_state_clauses_travel_with_the_status_part():
    order = (ro.STATUS, ro.MESSAGE, ro.SENDER, ro.REPLY, ro.TIME)
    assert compose_row_line(parts(edited="Editada"), custom_order=order) == (
        "Leído, Editada, hola. Ana, 12:11")


def test_start_markers_still_open_and_tail_still_follows():
    order = (ro.MESSAGE, ro.SENDER, ro.REPLY, ro.TIME, ro.STATUS)
    line = compose_row_line(
        parts(pinned="📌 Fijado", quoted="Cita: antes", reactions="Reacciones: 2."),
        custom_order=order)
    assert line == "📌 Fijado, hola. Ana, 12:11, Leído.\nCita: antes.\nReacciones: 2."


def test_system_event_reads_without_sender_or_reply():
    order = (ro.SENDER, ro.REPLY, ro.MESSAGE, ro.TIME, ro.STATUS)
    assert compose_row_line(parts(system=True, replying_to="resp. a Luis"),
                            custom_order=order) == "hola. 12:11, Leído."


def test_a_row_over_the_classic_limit_falls_back_to_the_default_line():
    long_parts = parts(body="x" * 600)
    order = (ro.TIME, ro.MESSAGE, ro.SENDER, ro.REPLY, ro.STATUS)
    assert compose_row_line(long_parts, custom_order=order, max_units=511) == (
        compose_row_line(long_parts, DEFAULT, max_units=511))


def test_the_mixin_reads_the_saved_order_and_passes_it():
    source = (ROOT / "client" / "ui" / "conversation_panel" /
              "message_rendering.py").read_text(encoding="utf-8")
    assert "custom = saved_order(self.main_window.settings)" in source
    assert "custom_order=custom" in source
