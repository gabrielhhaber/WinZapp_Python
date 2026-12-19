"""The two checklists of Settings > Online AI: the configuration they read and
write, with no window."""

from core.ai_media.config import KINDS
from ui.dialogs import ai_kinds_checklists as kc


def test_the_rows_cover_every_kind_and_every_option_once():
    assert [kind for kind, _ in kc.KIND_ROWS] == list(KINDS)
    keys = [key for key, _ in kc.OPTION_ROWS]
    assert len(keys) == len(set(keys)) == 7


def test_checked_kinds_follow_the_configuration():
    assert kc.checked_kinds({"image": True, "sticker": False, "audio": True}) == ["image", "audio"]


def test_checked_options_read_the_flat_keys():
    config = {"video_frames": "several", "context_caption": True, "ai_streaming": True}
    assert kc.checked_options(config) == ["several_frames", "context_caption", "streaming"]
    assert kc.checked_options({"video_frames": "one"}) == []


def test_chosen_is_the_inverse_of_the_loaders():
    config = {"kinds": {kind: kind != "pdf" for kind in KINDS}, "video_frames": "one",
              "context_caption": False, "context_quote": True, "ai_streaming": False,
              "summary_hierarchy": True, "read_answers": True, "hide_action_button": False}
    out = kc.chosen(kc.checked_kinds(config["kinds"]), kc.checked_options(config))
    assert out == config


def test_nothing_checked_turns_everything_off():
    out = kc.chosen([], [])
    assert not any(out["kinds"].values()) and out["video_frames"] == "one"
    assert out["context_quote"] is False and out["summary_hierarchy"] is False
