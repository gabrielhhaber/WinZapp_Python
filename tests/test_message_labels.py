"""The user's own label on a message (issue 1125): pure logic and the panel handlers on a stub."""
from types import SimpleNamespace

from core.message_labels import LABEL_FIELD, apply_label, carry_label, message_label, normalize_label
from core.message_stars import apply_star_fields, carry_over_stars, merge_star_state, remote_star_state
from ui.conversation_panel import message_labels as labels
from ui.conversation_panel.row_reading import compose_row_line


def test_normalize_label_collapses_whitespace_and_caps_length():
    assert normalize_label("  my \n  transcript\t") == "my transcript"
    assert normalize_label(None) == "" and normalize_label("   ") == ""
    long = normalize_label("é" * 500)
    assert len(long.encode("utf-16-le")) // 2 <= 200 and long


def test_message_label_ignores_non_text():
    assert message_label({LABEL_FIELD: " foto "}) == "foto"
    assert message_label({LABEL_FIELD: 3}) == "" and message_label({}) == ""


def test_carry_label_keeps_stored_unless_incoming_says_something():
    assert carry_label({}, {}, {LABEL_FIELD: "x"})[LABEL_FIELD] == "x"
    assert carry_label({LABEL_FIELD: ""}, {LABEL_FIELD: ""}, {LABEL_FIELD: "x"})[LABEL_FIELD] == ""


def test_resync_keeps_the_label_and_a_removal_wins():
    stored = {"key": {"id": "M"}, LABEL_FIELD: "important photo", "starred": True}
    incoming = {"key": {"id": "M"}, **remote_star_state({"star": True}, 10)}
    assert merge_star_state(incoming, stored)[LABEL_FIELD] == "important photo"
    assert merge_star_state({**incoming, LABEL_FIELD: ""}, stored)[LABEL_FIELD] == ""
    fresh = [{"key": {"id": "M"}}]
    carry_over_stars(fresh, [stored])
    assert fresh[0][LABEL_FIELD] == "important photo"
    plain = [{"key": {"id": "M"}}]
    apply_star_fields(plain, [stored])
    assert plain[0][LABEL_FIELD] == "important photo"


def test_apply_label_sets_and_removes():
    message = {}
    apply_label(message, "a")
    assert message == {LABEL_FIELD: "a"}
    apply_label(message, "")
    assert message == {}


def test_outcome_keys():
    assert labels.label_outcome_key("", "a") == "message_label_saved"
    assert labels.label_outcome_key("a", "a") == "message_label_unchanged"
    assert labels.label_outcome_key("a", "") == "message_label_removed"
    assert labels.label_outcome_key("", "") == "message_label_unchanged"


def test_row_reads_the_label_after_the_status_clauses():
    parts = {"body": "Photo", "sender": "Ana", "replying_to": "", "hide_sender": False,
             "system": False, "label": "Label: invoice"}
    assert "Label: invoice" in compose_row_line(parts)


class Panel(labels.MessageLabelsMixin):
    def __init__(self, answer="new"):
        self.conversation = {"remoteJid": "x@s.whatsapp.net"}
        self.outputs, self.writes, self.repainted = [], [], []
        self.answer = answer
        self.main_window = SimpleNamespace(
            i18n=SimpleNamespace(t=lambda key: key),
            output=lambda text, **kw: self.outputs.append(text),
            db=SimpleNamespace(update_message_star_state=lambda *a: self.writes.append(a)),
            _msg_bg_executor=SimpleNamespace(submit=lambda fn: fn()))

    def _reject_system_event_action(self, msg):
        return False

    def _ask_message_label(self, current):
        return self.answer

    def _repaint_or_repopulate(self, ids):
        self.repainted.append(ids)


def test_setting_a_label_stores_repaints_and_confirms():
    panel, msg = Panel("my photo"), {"key": {"id": "M"}}
    panel._on_menu_message_label(msg)
    assert msg[LABEL_FIELD] == "my photo"
    assert panel.writes == [("x@s.whatsapp.net", "M", {LABEL_FIELD: "my photo"})]
    assert panel.repainted == [["M"]] and panel.outputs == ["message_label_saved"]


def test_cancel_and_unchanged_write_nothing():
    panel, msg = Panel(None), {"key": {"id": "M"}, LABEL_FIELD: "a"}
    panel._on_menu_message_label(msg)
    assert panel.writes == [] and panel.outputs == []
    panel.answer = "a"
    panel._on_menu_message_label(msg)
    assert panel.writes == [] and panel.outputs == ["message_label_unchanged"]


def test_removing_a_label_persists_an_empty_one():
    panel, msg = Panel(), {"key": {"id": "M"}, LABEL_FIELD: "a"}
    panel._on_menu_remove_message_label(msg)
    assert LABEL_FIELD not in msg
    assert panel.writes == [("x@s.whatsapp.net", "M", {LABEL_FIELD: ""})]
    assert panel.outputs == ["message_label_removed"]
