"""Reading another copy of an account, and the shared atomic write."""

import os

import pytest

from core.account_folders import read_json, same_dir
from core.atomic_json import replace_json


def test_one_folder_written_two_ways(tmp_path):
    (tmp_path / "a").mkdir()
    assert same_dir(tmp_path / "a", os.path.join(str(tmp_path), "a", "..", "a"))
    assert not same_dir(tmp_path / "a", tmp_path)


def test_a_file_that_is_not_json_reads_as_nothing(tmp_path):
    path = tmp_path / "x.json"
    assert read_json(path) is None
    path.write_text("{", encoding="utf-8")
    assert read_json(path) is None
    path.write_text('{"a": "é"}', encoding="utf-8")
    assert read_json(path) == {"a": "é"}


def test_a_replaced_file_leaves_no_temporary(tmp_path):
    path = str(tmp_path / "state.json")
    replace_json(path, {"n": 1})
    replace_json(path, {"n": 2})
    assert read_json(path) == {"n": 2}
    assert os.listdir(tmp_path) == ["state.json"]


def test_a_failed_write_keeps_the_old_file(tmp_path):
    path = str(tmp_path / "state.json")
    replace_json(path, {"n": 1})
    with pytest.raises(TypeError):
        replace_json(path, {"n": object()})
    assert read_json(path) == {"n": 1}
