"""core/accessible_ab.py: the environment switch for running without accessibles."""

from types import SimpleNamespace

from core import accessible_ab


def _wx():
    class Window:
        def SetAccessible(self, accessible):
            self.attached = accessible
    return SimpleNamespace(Window=Window)


def test_off_by_default_and_for_other_values():
    for environ in ({}, {accessible_ab.ENVIRONMENT_VARIABLE: ""},
                    {accessible_ab.ENVIRONMENT_VARIABLE: "0"}):
        wx = _wx()
        assert accessible_ab.apply(wx, environ) is False
        window = wx.Window()
        window.SetAccessible("object")
        assert window.attached == "object"


def test_on_makes_set_accessible_a_no_op():
    wx = _wx()
    assert accessible_ab.apply(wx, {accessible_ab.ENVIRONMENT_VARIABLE: " 1 "}) is True
    window = wx.Window()
    window.SetAccessible("object")
    assert not hasattr(window, "attached")


def test_setting_turns_it_on_without_the_environment():
    wx = _wx()
    assert accessible_ab.apply(wx, {}, enabled_by_setting=True) is True
    window = wx.Window()
    window.SetAccessible("object")
    assert not hasattr(window, "attached")


def test_setting_enabled_reads_the_key_and_survives_errors():
    class Store:
        def get(self, key):
            assert key == "remove_button_shortcuts"
            return True

    class Broken:
        def get(self, key):
            raise OSError

    assert accessible_ab.setting_enabled(Store()) is True
    assert accessible_ab.setting_enabled(Broken()) is False


def test_setting_enabled_in_reads_the_stored_value(tmp_path):
    assert accessible_ab.setting_enabled_in(str(tmp_path)) is False
    from app_settings import AppSettings
    AppSettings(str(tmp_path)).set("remove_button_shortcuts", True)
    assert accessible_ab.setting_enabled_in(str(tmp_path)) is True


def test_setting_enabled_in_survives_an_unusable_directory(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert accessible_ab.setting_enabled_in(str(blocker / "sub")) is False
