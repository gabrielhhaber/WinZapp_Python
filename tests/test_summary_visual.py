"""Pictures and videos in an AI summary: which ones are described (pure logic)."""
from core.ai_media.summary_visual import (
    MAX_VISUAL_DESCRIPTIONS, kinds_of, visual_kind, visual_to_describe,
)


def msg(mid, kind):
    return {"key": {"id": mid}, "messageType": kind, "message": {}}


IMAGE, VIDEO, AUDIO, TEXT, STICKER = "imageMessage", "videoMessage", "audioMessage", "conversation", "stickerMessage"


def test_only_pictures_and_videos_count():
    assert visual_kind(msg("1", IMAGE)) == "image"
    assert visual_kind(msg("2", VIDEO)) == "video"
    for other in (AUDIO, TEXT, STICKER):
        assert visual_kind(msg("3", other)) == ""
    assert visual_kind(None) == ""


def test_a_message_with_a_description_or_without_a_provider_is_not_described():
    rows = [msg("1", IMAGE), msg("2", IMAGE), msg("3", VIDEO), msg("4", TEXT)]
    to_run, over = visual_to_describe(
        rows, has_description=lambda m: m["key"]["id"] == "1", can_describe=lambda m: m["key"]["id"] != "3")
    assert [m["key"]["id"] for m in to_run] == ["2"] and over == 0


def test_the_newest_ones_are_kept_when_there_are_too_many():
    rows = [msg(str(n), IMAGE) for n in range(MAX_VISUAL_DESCRIPTIONS + 3)]
    to_run, over = visual_to_describe(rows, lambda m: False, lambda m: True)
    assert [m["key"]["id"] for m in to_run] == [str(n) for n in range(3, MAX_VISUAL_DESCRIPTIONS + 3)]
    assert over == 3


def test_a_zero_limit_describes_nothing():
    to_run, over = visual_to_describe([msg("1", IMAGE)], lambda m: False, lambda m: True, limit=0)
    assert to_run == [] and over == 1


def test_kinds_come_in_a_fixed_order_without_repeats():
    rows = [msg("1", VIDEO), msg("2", IMAGE), msg("3", VIDEO), msg("4", TEXT)]
    assert kinds_of(rows) == ["image", "video"]
    assert kinds_of([msg("1", TEXT)]) == []
