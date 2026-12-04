from core.media_tab_order import (
    DEFAULT_MEDIA_SORT, MEDIA_SIZE_KEY, MEDIA_SORT_ORDERS, media_display_name, media_file_size,
    sort_media_messages, wpp_media_size,
)


def _doc(ts, name, size=None):
    body = {"fileName": name}
    if size is not None:
        body["fileLength"] = size
    return {"messageType": "documentMessage", "messageTimestamp": ts,
            "message": {"documentMessage": body}}


def _photo(ts, size=None, caption=""):
    body = {"caption": caption}
    if size is not None:
        body[MEDIA_SIZE_KEY] = size
    return {"messageType": "imageMessage", "messageTimestamp": ts,
            "message": {"imageMessage": body}}


def _link(ts, url):
    return {"messageType": "extendedTextMessage", "messageTimestamp": ts,
            "message": {"extendedTextMessage": {"text": url, "matchedText": url}}}


def _ids(messages):
    return [m["messageTimestamp"] for m in messages]


def test_default_is_what_the_tab_always_showed():
    assert DEFAULT_MEDIA_SORT == "oldest"
    assert MEDIA_SORT_ORDERS[0] == DEFAULT_MEDIA_SORT


def test_size_is_read_from_any_media_payload():
    assert media_file_size(_photo(1, 2048)) == 2048
    assert media_file_size(_doc(1, "a.pdf", "512")) == 512


def test_size_is_none_when_missing_or_unusable():
    assert media_file_size(_photo(1)) is None
    assert media_file_size(_photo(1, 0)) is None
    assert media_file_size(_doc(1, "a.pdf", "big")) is None
    assert media_file_size(_link(1, "https://example.org")) is None
    assert media_file_size(None) is None


def test_oldest_and_newest_follow_the_message_time():
    msgs = [_photo(30), _photo(10), _photo(20)]
    assert _ids(sort_media_messages(msgs, "oldest")) == [10, 20, 30]
    assert _ids(sort_media_messages(msgs, "newest")) == [30, 20, 10]


def test_equal_times_keep_incoming_order_both_ways():
    a, b = _photo(5, caption="a"), _photo(5, caption="b")
    assert sort_media_messages([a, b], "oldest") == [a, b]
    assert sort_media_messages([a, b], "newest") == [a, b]


def test_unknown_size_goes_last_in_both_directions():
    msgs = [_photo(1, 100), _photo(2), _photo(3, 900), _link(4, "https://x.org")]
    assert _ids(sort_media_messages(msgs, "largest")) == [3, 1, 2, 4]
    assert _ids(sort_media_messages(msgs, "smallest")) == [1, 3, 2, 4]


def test_name_ignores_case_and_accents_and_puts_nameless_last():
    msgs = [_doc(1, "zebra.pdf"), _photo(2), _doc(3, "Álbum.pdf"), _doc(4, "beta.pdf")]
    assert _ids(sort_media_messages(msgs, "name")) == [3, 4, 1, 2]


def test_display_name_prefers_file_name_then_link():
    assert media_display_name(_doc(1, "report.pdf")) == "report.pdf"
    assert media_display_name(_link(1, "https://example.org")) == "https://example.org"
    assert media_display_name(_photo(1)) == ""


def test_unknown_order_and_input_are_left_alone():
    msgs = [_photo(2), _photo(1)]
    assert sort_media_messages(msgs, "nonsense") == msgs
    assert sort_media_messages(msgs, "newest") is not msgs
    assert sort_media_messages([], "name") == []


def test_wpp_media_size_reads_either_engines_field():
    assert wpp_media_size({"size": 2048}) == 2048
    assert wpp_media_size({"fileLength": "512"}) == 512
    assert wpp_media_size({"mediaData": {"size": 99}}) == 99


def test_wpp_media_size_is_zero_when_nothing_usable_is_reported():
    assert wpp_media_size({}) == 0
    assert wpp_media_size({"size": 0}) == 0
    assert wpp_media_size({"size": "big", "mediaData": "x"}) == 0
    assert wpp_media_size(None) == 0


def test_a_documents_size_is_read_from_file_length():
    assert media_file_size(_doc(1, "a.pdf", 300)) == 300
