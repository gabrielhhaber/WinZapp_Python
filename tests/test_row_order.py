"""Settings > Accessibility > Spoken content > "Reading order...": the five parts
of a message-list row in the user's order. Only the list follows it."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client"))

from ui.conversation_panel import row_order as ro  # noqa: E402
from ui.conversation_panel.own_sender import row_lead  # noqa: E402


def row(order, msg="hola", sender="Ana", reply="", time="12:11", status="Leído"):
    return ro.compose_row(order, msg, sender, reply, time, status, True)


def test_nothing_saved_leaves_the_row_to_the_profile():
    assert ro.saved_order({}) is None
    assert ro.saved_order(None) is None
    assert ro.saved_order({"speech_content": {"message_row_order": []}}) is None


def test_a_saved_order_wins_and_bad_ones_are_ignored():
    custom = [ro.TIME, ro.MESSAGE, ro.SENDER, ro.REPLY, ro.STATUS]
    assert ro.saved_order({"speech_content": {"message_row_order": custom}}) == tuple(custom)
    for bad in (["message"], ["message"] * 5, custom + ["time"], "x",
                [ro.MESSAGE, ro.SENDER, ro.REPLY, ro.TIME, "quote"], [1, 2, 3, 4, 5]):
        assert ro.saved_order({"speech_content": {"message_row_order": bad}}) is None


def test_every_order_has_all_five_parts_once():
    assert sorted(ro.FIELDS) == sorted(ro.NAME_FIRST) == sorted(ro.MESSAGE_FIRST)
    assert len(set(ro.FIELDS)) == 5


def test_name_first_matches_row_lead():
    assert row(ro.NAME_FIRST, time="", status="") == row_lead("Ana", "", "hola")
    assert row(ro.NAME_FIRST, reply="resp. a Luis", time="", status="") == row_lead(
        "Ana", "resp. a Luis", "hola")


def test_time_and_status_follow_in_the_old_orders():
    assert row(ro.NAME_FIRST) == "Ana: hola. 12:11, Leído."
    assert row(ro.MESSAGE_FIRST) == "hola. Ana, 12:11, Leído."


def test_custom_orders():
    assert row((ro.TIME, ro.STATUS, ro.SENDER, ro.MESSAGE, ro.REPLY)) == "12:11, Leído, Ana: hola"
    assert row((ro.STATUS, ro.TIME, ro.MESSAGE, ro.REPLY, ro.SENDER), reply="resp. a Luis") == (
        "Leído, 12:11, hola. resp. a Luis, Ana")
    assert row((ro.SENDER, ro.TIME, ro.REPLY, ro.MESSAGE, ro.STATUS), reply="resp. a Luis") == (
        "Ana, 12:11, resp. a Luis: hola. Leído.")


def test_empty_parts_are_left_out_without_stray_separators():
    assert row(ro.NAME_FIRST, sender="", time="", status="") == "hola"
    assert row(ro.MESSAGE_FIRST, msg="", time="", status="") == "Ana"
    assert row((ro.TIME, ro.SENDER, ro.MESSAGE, ro.REPLY, ro.STATUS), sender="", status="") == "12:11, hola"
    assert row(ro.NAME_FIRST, msg="", sender="", reply="", time="", status="") == ""


def test_no_part_is_dropped_or_added():
    order = (ro.STATUS, ro.REPLY, ro.TIME, ro.MESSAGE, ro.SENDER)
    text = row(order, reply="R", msg="M", sender="S", time="T", status="E")
    assert sorted(text.replace(":", "").replace(",", "").replace(".", "").split()) == ["E", "M", "R", "S", "T"]
