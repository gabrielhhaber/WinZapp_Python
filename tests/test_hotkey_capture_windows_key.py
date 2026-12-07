"""The "show WinZapp" capture field records the Windows key as MOD_WIN."""
import types

from ui.dialogs.settings_dialog import _HotkeyCapture


class _Event:
    def __init__(self, vk, ctrl=False, alt=False, shift=False, win=False):
        self.vk, self.ctrl, self.alt, self.shift, self.win = vk, ctrl, alt, shift, win
        self.skipped = False

    def GetRawKeyCode(self):
        return self.vk

    def ControlDown(self):
        return self.ctrl

    def AltDown(self):
        return self.alt

    def ShiftDown(self):
        return self.shift

    def MetaDown(self):
        return self.win

    def Skip(self):
        self.skipped = True


def _press(event):
    field = types.SimpleNamespace(_vk=0, _mod=0, SetValue=lambda text: None)
    _HotkeyCapture._on_key_down(field, event)
    return field


def test_win_ctrl_w_is_captured_with_the_win_bit():
    field = _press(_Event(ord("W"), ctrl=True, win=True))
    assert (field._vk, field._mod) == (ord("W"), 0x0002 | 0x0008)


def test_win_alone_with_a_letter_is_still_refused():
    field = _press(_Event(ord("W"), win=True))
    assert (field._vk, field._mod) == (0, 0)


def test_ctrl_w_without_win_has_no_win_bit():
    field = _press(_Event(ord("W"), ctrl=True))
    assert field._mod == 0x0002
