"""The Download button gives itself back and says why when a download fails.

It used to swallow everything: "downloading", then the button again, and not a
word. A message box is what Open and Save As already answered with."""
import errno
from types import SimpleNamespace

import pytest

import ui.conversation_panel.media_files as module
from core import media_failure
from ui.conversation_panel.media_files import MediaFilesMixin


class _Button:
    def __init__(self):
        self.shown = None

    def Show(self):
        self.shown = True

    def Hide(self):
        self.shown = False

    def SetLabel(self, label):
        pass


class _Thread:
    def __init__(self, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


def _press(monkeypatch, tmp_path, download, selected_later=True):
    """One press on Download with `download(path)` as the engine's answer:
    (the message boxes, the panel)."""
    boxes = []

    def call_after(fn, *args, **kwargs):
        if fn is module.wx.MessageBox:
            boxes.append(args[0])
        else:
            fn(*args, **kwargs)
    path = tmp_path / "one.wzmedia"
    monkeypatch.setattr(module.wx, "CallAfter", call_after)
    monkeypatch.setattr(module.threading, "Thread", _Thread)
    monkeypatch.setattr(module, "cached_media_path", lambda *a: str(path))
    msg = {"key": {"id": "one"}, "messageType": "documentMessage"}
    panel = SimpleNamespace(
        main_window=SimpleNamespace(
            i18n=SimpleNamespace(t=lambda key: key), app_name="WinZapp", _wa_connected=True,
            output=lambda *a: None, handle_media_message=lambda msg, **kw: download(path)),
        messages_list=SimpleNamespace(GetFirstSelected=lambda: 0), _sorted_messages=[msg],
        _action_download_btn=_Button(), _action_open_btn=_Button(), _action_save_as_btn=_Button(),
        _download_progress={}, conversation_panel=SimpleNamespace(Layout=lambda: None),
        _hide_media_transfer_gauge=lambda: None, _show_media_transfer_gauge=lambda: None,
        _sync_media_action_slot_visibility=lambda: None,
        _transfer_owns_gauge=lambda key: selected_later, update_message_download_progress=None)
    for name in ("_attempt_media_download", "_report_media_failure"):
        method = getattr(MediaFilesMixin, name)
        setattr(panel, name, lambda *a, _m=method, **kw: _m(panel, *a, **kw))
    MediaFilesMixin._on_action_download(panel, None)
    return boxes, panel


def _raises(error):
    def download(path):
        raise error
    return download


def test_a_download_that_worked_says_nothing(monkeypatch, tmp_path):
    boxes, panel = _press(monkeypatch, tmp_path, lambda path: path.write_bytes(b"file"))
    assert boxes == []
    assert panel._action_open_btn.shown and panel._action_download_btn.shown is False


@pytest.mark.parametrize("download, told", [
    (lambda path: False, "media_download_failed"),
    (_raises(RuntimeError("410")), "media_download_failed"),
    (_raises(OSError(errno.ENOSPC, "full")), "save_as_disk_full"),
])
def test_a_download_that_failed_says_why_and_gives_the_button_back(
        monkeypatch, tmp_path, download, told):
    boxes, panel = _press(monkeypatch, tmp_path, download)
    assert boxes == [told]
    assert panel._action_download_btn.shown and panel._action_open_btn.shown is None


def test_the_engines_own_reason_is_the_one_told(monkeypatch, tmp_path):
    def gone(path):
        media_failure.note("one", '{"code": "media_gone_from_phone"}')
    assert _press(monkeypatch, tmp_path, gone)[0] == ["media_download_gone_from_phone"]


def test_the_buttons_of_another_message_are_left_alone(monkeypatch, tmp_path):
    """The user moved on while it ran: the failure is told, but the action
    buttons on screen belong to the row selected now."""
    boxes, panel = _press(monkeypatch, tmp_path, lambda path: False, selected_later=False)
    assert boxes == ["media_download_failed"]
    assert panel._action_download_btn.shown is False


def test_a_second_press_while_the_file_is_on_its_way_starts_nothing(monkeypatch, tmp_path):
    """The button is back after the user left the row and returned. Two
    downloads told two different reasons for the same file."""
    tries = []

    def download(path):
        tries.append(path)
        if len(tries) == 1:
            MediaFilesMixin._on_action_download(panels[0], None)
        return False
    panels = []
    real = MediaFilesMixin._on_action_download
    monkeypatch.setattr(MediaFilesMixin, "_on_action_download",
                        lambda panel, event: (panels.append(panel), real(panel, event)))
    boxes, panel = _press(monkeypatch, tmp_path, download)
    assert (len(tries), boxes) == (1, ["media_download_failed"])
    # and it can be tried again afterwards
    assert panel._downloading_media_ids == set()
    MediaFilesMixin._on_action_download(panel, None)
    assert len(tries) == 2
