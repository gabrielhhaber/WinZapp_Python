"""What WinZapp keeps of a sticker, how it names one, and the descriptor
both engines send or favourite (core/stickers.py)."""

from core.stickers import (
    clean_descriptor, clean_descriptors, descriptor_line, kind_key, pack_sticker_lines,
    sticker_details_from_wpp, sticker_line, sticker_pack_from_wpp, sticker_pack_line, sticker_pack_title)


class _I18n:
    WORDS = {
        "sticker": "sticker", "sticker_animated": "animated sticker",
        "sticker_with_sound": "sticker with sound",
        "sticker_animated_with_sound": "animated sticker with sound",
        "sticker_part_avatar": "avatar", "sticker_part_ai": "made with AI",
        "sticker_pack_part_animated": "animated",
        "sticker_part_reaction": "as a reaction", "sticker_part_animated": "animated",
        "sticker_part_sound": "with sound", "sticker_part_premium": "premium",
        "sticker_numbered": "sticker {number}", "sticker_pack": "sticker pack",
        "sticker_pack_by": "by {publisher}", "sticker_pack_count": "stickers: {count}",
    }

    def t(self, key):
        return self.WORDS[key]


I18N = _I18n()
SOUND = {"directPath": "/v/t62/sound", "mediaKey": "c291bmQ=", "mimetype": "audio/ogg"}


def test_the_flags_emojis_and_label_of_a_received_sticker_are_kept():
    wpp = {"type": "sticker", "isAnimated": True, "emojis": ["😂", " ", "🎉"],
           "accessibilityLabel": " A cat laughing ", "isAvatar": False,
           "mediaData": {"isAiSticker": True}}
    assert sticker_details_from_wpp(wpp) == {
        "isAnimated": True, "isAiSticker": True, "emojis": ["😂", "🎉"],
        "accessibilityLabel": "A cat laughing"}
    assert sticker_details_from_wpp({"emojis": "😀 😃"}) == {"emojis": ["😀", "😃"]}
    assert sticker_details_from_wpp({"emojis": ["x" * 50000, "👨‍👩‍👧‍👦"]}) == {"emojis": ["👨‍👩‍👧‍👦"]}
    assert sticker_details_from_wpp(None) == {}


def test_a_sticker_sent_as_a_reaction_keeps_the_message_it_reacts_to():
    wpp = {"associationType": "STICKER_ANNOTATION",
           "parentMsgKey": {"_serialized": "false_1@c.us_ABC"}}
    assert sticker_details_from_wpp(wpp) == {"reactionTo": "false_1@c.us_ABC"}
    assert sticker_details_from_wpp({"kind": "AssociatedSticker",
                                     "parentMsgKey": "true_1@c.us_X"}) == {"reactionTo": "true_1@c.us_X"}
    assert sticker_details_from_wpp({"parentMsgKey": "true_1@c.us_X"}) == {}


def test_the_kind_says_animated_and_sound_together():
    assert kind_key({}) == "sticker"
    assert kind_key({"isLottie": True}) == "sticker_animated"
    assert kind_key({"stickerAudio": SOUND}) == "sticker_with_sound"
    assert kind_key({"isAnimated": True, "stickerAudio": SOUND}) == "sticker_animated_with_sound"
    # a favourite keeps only the file's fields: Lottie is known by its mimetype
    assert kind_key({"mimetype": "application/was"}) == "sticker_animated"


def test_the_list_line_reads_kind_then_what_the_sticker_shows():
    assert sticker_line({}, I18N) == "sticker"
    assert sticker_line({"isAnimated": True, "stickerAudio": SOUND, "emojis": ["😂"],
                         "accessibilityLabel": "A cat laughing", "isAvatar": True},
                        I18N) == "animated sticker with sound, avatar, A cat laughing, 😂"
    assert sticker_line({"reactionTo": "x"}, I18N) == "sticker, as a reaction"
    assert sticker_line(None, I18N) == "sticker"


def test_a_picker_row_starts_with_what_tells_stickers_apart():
    assert descriptor_line({"emojis": ["🥇"], "isLottie": True}, 1, I18N) == "🥇, animated"
    assert descriptor_line({"stickerAudio": SOUND}, 3, I18N) == "sticker 3, with sound"
    assert descriptor_line({"accessibilityLabel": "Thumbs up", "premium": 1}, 2,
                           I18N) == "Thumbs up, premium"


def _descriptor(**extra):
    base = {"filehash": "FH", "mediaKey": "MK", "directPath": "/v/t62/x", "encFilehash": "EF",
            "mimetype": "image/webp", "width": 512, "junk": "dropped"}
    base.update(extra)
    return base


def test_a_descriptor_keeps_only_what_an_engine_needs_and_its_sound():
    d = clean_descriptor(_descriptor(stickerAudio=dict(SOUND, waveform="w"), emojis="😀 😃"))
    assert d["id"] == "FH" and "junk" not in d
    assert d["emojis"] == ["😀", "😃"]
    assert d["stickerAudio"] == SOUND


def test_a_descriptor_without_keys_or_path_cannot_be_sent():
    assert clean_descriptor(_descriptor(filehash="")) == {}
    assert clean_descriptor(_descriptor(mediaKey=None)) == {}
    assert clean_descriptor(_descriptor(directPath="")) == {}
    assert clean_descriptor(_descriptor(directPath="", deprecatedMms3Url="https://mmg/x"))
    assert clean_descriptor("x") == {}


def test_a_broken_sound_is_dropped_but_the_sticker_stays():
    d = clean_descriptor(_descriptor(stickerAudio={"duration": 3}))
    assert d and "stickerAudio" not in d


def test_an_unknown_mimetype_becomes_the_sticker_one():
    assert clean_descriptor(_descriptor(mimetype="image/png"))["mimetype"] == "image/webp"
    assert clean_descriptor(_descriptor(mimetype="", isLottie=True))["mimetype"] == "application/was"


def test_descriptors_are_listed_once_each():
    items = [_descriptor(), _descriptor(), _descriptor(filehash="B"), {"filehash": "C"}, 7]
    assert [d["filehash"] for d in clean_descriptors(items)] == ["FH", "B"]
    assert clean_descriptors(None) == []


def test_a_shared_pack_keeps_its_name_author_and_what_each_sticker_shows():
    wpp = {"type": "sticker-pack", "filename": "Cats", "stickerPackPublisher": "Ana",
           "description": "Funny cats", "caption": "", "stickerPackId": "P1",
           "stickers": [{"emojis": ["😺"], "accessibilityLabel": "Cat waving", "audio": {"x": 1}},
                        {"emojis": [], "isAnimated": True}, "junk"]}
    pack = sticker_pack_from_wpp(wpp)
    assert pack["name"] == "Cats" and pack["publisher"] == "Ana" and pack["packId"] == "P1"
    assert pack["stickers"] == [{"emojis": ["😺"], "accessibilityLabel": "Cat waving",
                                 "hasSound": True}, {"isAnimated": True}, {}]
    assert "caption" not in pack
    assert sticker_pack_line(pack, I18N) == (
        "sticker pack Cats, by Ana, stickers: 3, with sound, Funny cats")
    assert sticker_pack_title(pack, I18N) == "sticker pack Cats, by Ana"
    assert pack_sticker_lines(pack, I18N) == [
        "Cat waving, 😺, with sound", "sticker 2, animated", "sticker 3"]


def test_an_empty_pack_still_reads_as_a_pack():
    assert sticker_pack_line({}, I18N) == "sticker pack"
    assert sticker_pack_from_wpp(None) == {}
    assert pack_sticker_lines(None, I18N) == []
