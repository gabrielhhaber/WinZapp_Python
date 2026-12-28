"""Session name and body file: nothing that leaves data or reads the disk."""
import asyncio
import base64

import pytest

import inputs


@pytest.mark.parametrize("name", ["account1", "My_Account-2", "a" * 128])
def test_common_session_names_are_accepted(name):
    assert inputs.valid_session_name(name)


@pytest.mark.parametrize("name", ["", "..", "../x", "a/b", "a\\b", "c:", "a b", "a" * 129, None])
def test_a_name_that_leaves_the_folder_is_refused(name):
    assert not inputs.valid_session_name(name)


def test_body_bytes_accepts_data_uri_and_plain_base64():
    data = b"\x89PNG-fake"
    b64 = base64.b64encode(data).decode()
    assert inputs.body_bytes({"path": "data:image/png;base64," + b64}) == data
    assert inputs.body_bytes({"path": b64}) == data


@pytest.mark.parametrize("path", ["/etc/passwd", "C:\\Users\\x\\secret.key", "../../x.png", "", None])
def test_body_bytes_never_reads_a_disk_path(path):
    with pytest.raises(ValueError):
        inputs.body_bytes({"path": path})


def test_whole_text_joins_the_two_halves_of_an_emoji():
    assert inputs.whole_text("ok \ud83d\udcbb!") == "ok \U0001F4BB!"


def test_whole_text_drops_a_half_without_its_pair():
    # what send-mentioned received: "\ud83d" alone at position 12
    assert inputs.whole_text("@Fulano oi \ud83d tudo") == "@Fulano oi  tudo"
    assert inputs.whole_text("\udcbb") == ""


@pytest.mark.parametrize("value", ["", "plain text", "ja \U0001F600", None, 5])
def test_whole_text_leaves_valid_text_alone(value):
    assert inputs.whole_text(value) == value


class _Request:
    def __init__(self, answer):
        self.answer = answer

    async def json(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize("read", [inputs.body_of, inputs.json_object])
@pytest.mark.parametrize("answer, expected", [
    ({"a": 1}, {"a": 1}), ([1], {}), ("text", {}), (None, {}), (ValueError("not JSON"), {})])
def test_a_body_that_is_not_a_json_object_reads_as_empty(read, answer, expected):
    assert asyncio.run(read(_Request(answer))) == expected


def test_only_json_object_lets_the_too_large_answer_through():
    """The two differ on purpose: routes read with json_object() answer 413."""
    from aiohttp import web
    too_large = web.HTTPRequestEntityTooLarge(max_size=1, actual_size=2)
    assert asyncio.run(inputs.body_of(_Request(too_large))) == {}
    with pytest.raises(web.HTTPRequestEntityTooLarge):
        asyncio.run(inputs.json_object(_Request(too_large)))
