"""The "Use old WhatsApp sounds (2016)" option: the classic/ files in the
default pack, the events they replace, and how a WhatsApp-only sound
install (core/sound_selection) treats them.
"""
import hashlib
import os
import shutil

import pytest
from pathlib import Path

from core import sound_selection as sel
from core import sound_system as ss

ROOT = Path(__file__).resolve().parents[1]
REAL_PACK = ROOT / "client" / "sounds" / "default"


@pytest.fixture
def PACK(tmp_path):
    """The default pack with the four classic files in place, as after the
    optional download (the files are not shipped)."""
    pack = tmp_path / "default"
    shutil.copytree(REAL_PACK, pack)
    folder = pack / ss.CLASSIC_SOUNDS_FOLDER
    folder.mkdir(exist_ok=True)
    for name in set(ss.CLASSIC_EVENT_FILES.values()) | set(ss.CLASSIC_ONLY_EVENT_FILES.values()):
        (folder / name).write_bytes(b"RIFFfake")
    return pack


def _default_pack(folder):
    pack = ss._load_pack("default", str(folder))
    assert pack is not None
    return pack


def test_the_classic_files_are_not_shipped():
    folder = REAL_PACK / ss.CLASSIC_SOUNDS_FOLDER
    assert sorted(p.name for p in folder.iterdir()) == ["SOURCE.md"]
    assert not ss.classic_sounds_installed(_default_pack(REAL_PACK))


def test_the_pinned_digests_match_source_md():
    from core import classic_sounds_download as dl
    text = (REAL_PACK / ss.CLASSIC_SOUNDS_FOLDER / "SOURCE.md").read_text(encoding="utf-8")
    assert dl.APK_URL in text
    for _entry, (name, _size, digest) in dl.ENTRIES.items():
        assert name in text and digest in text
    names = set(ss.CLASSIC_EVENT_FILES.values()) | set(ss.CLASSIC_ONLY_EVENT_FILES.values())
    assert names == {name for name, _s, _d in dl.ENTRIES.values()}


def test_the_option_covers_exactly_the_2016_events():
    # Received messages in the OPEN conversation only (notifications keep
    # their normal sounds), the
    # recording start, the send moment — which 2016 played the stop
    # sound for, there being no separate "voice note sent" tone then — and
    # discarding a recording, which gets the error sound, the 2016 set's
    # only "negative" one (it has no cancel tone of its own). The
    # text-message send sound is NOT here: 2016's is identical to the
    # current one, so there was nothing to replace.
    assert sorted(ss.CLASSIC_EVENT_FILES) == [
        "message_current",
        "voicemsg_discard",
        "voicemsg_send",
        "voicemsg_startrecording",
    ]
    assert sorted(ss.CLASSIC_ONLY_EVENT_FILES) == ["voicemsg_errorrecording"]


def test_resolution_finds_the_file_and_ignores_unmapped_events(PACK):
    pack = _default_pack(PACK)
    path = ss.resolve_classic_sound_path(pack, "message_current")
    assert path and os.path.isfile(path) and path.endswith("incomingshort.m4a")
    assert ss.resolve_classic_sound_path(pack, "message_sent") == ""
    assert ss.resolve_classic_sound_path(None, "message_current") == ""


def test_resolution_falls_back_once_a_whatsapp_only_install_pruned(PACK):
    sel.prune_to_whatsapp(str(PACK.parent))
    pruned = _default_pack(PACK)
    assert ss.resolve_classic_sound_path(pruned, "message_current") == ""


def test_a_whatsapp_only_install_leaves_the_classic_sounds_out():
    assert not sel.is_whatsapp_original("classic/incomingshort.m4a")
    assert not sel.is_whatsapp_original("classic/voice_note_start.wav")
    assert not sel.is_whatsapp_original("classic/voice_note_stop.wav")
    assert not sel.is_whatsapp_original("classic/voice_note_error.wav")
    # The provenance note is not a sound, so it stays either way.
    assert sel.is_whatsapp_original("classic/SOURCE.md")


def test_classic_sounds_installed_reports_the_full_set(PACK):
    assert ss.classic_sounds_installed(_default_pack(PACK))
    assert not ss.classic_sounds_installed(None)


def test_classic_sounds_installed_false_once_pruned(PACK):
    sel.prune_to_whatsapp(str(PACK.parent))
    assert not ss.classic_sounds_installed(_default_pack(PACK))


# The Listen button of Settings > Sound events plays what the program plays.
def _preview(PACK, key, override="", classic=False):
    import sys
    sys.path.insert(0, str(ROOT / "client"))
    from ui.dialogs.sound_event_files import preview_path
    pack = _default_pack(PACK)
    return preview_path(pack, pack, key, override, classic)


def test_listen_plays_the_classic_file_when_the_option_is_on(PACK):
    pack = _default_pack(PACK)
    for key in ss.CLASSIC_EVENT_FILES:
        assert _preview(PACK, key, classic=True) == ss.resolve_classic_sound_path(pack, key)
        assert os.path.join(ss.CLASSIC_SOUNDS_FOLDER, ss.CLASSIC_EVENT_FILES[key]) in _preview(PACK, key, classic=True)


def test_listen_plays_the_normal_file_when_the_option_is_off(PACK):
    pack = _default_pack(PACK)
    for key in ss.CLASSIC_EVENT_FILES:
        assert _preview(PACK, key, classic=False) == ss.resolve_sound_event_path(pack, pack, key, "")
        assert ss.CLASSIC_SOUNDS_FOLDER not in _preview(PACK, key, classic=False)


def test_listen_keeps_a_custom_file_over_the_classic_one(PACK, tmp_path):
    custom = tmp_path / "mine.wav"
    custom.write_bytes(b"RIFF")
    assert _preview(PACK, "message_current", str(custom), classic=True) == str(custom)


def test_listen_keeps_the_normal_file_for_an_event_without_a_classic_one(PACK):
    key = next(k for k, _f in ss.SOUND_EVENTS if k not in ss.CLASSIC_EVENT_FILES)
    assert _preview(PACK, key, classic=True) == _preview(PACK, key, classic=False)


# The real dialog: the path field shows the file in use when the event has no
# file of its own, so Listen must not mistake that text for the user's choice.
class _Field:
    def __init__(self):
        self.value = ""

    def GetValue(self):
        return self.value

    def ChangeValue(self, value):
        self.value = value


def _fake_dialog(pack, ticked, settings=None, key="message_current"):
    import sys
    from types import SimpleNamespace
    sys.path.insert(0, str(ROOT / "client"))
    index = [k for k, _f in ss.SOUND_EVENTS].index(key)
    return SimpleNamespace(
        main_window=SimpleNamespace(_sound_packs={"default": pack}, _default_sound_pack=pack),
        _current_pack_id="default",
        _pack_event_settings=settings or {},
        _sound_events_list=SimpleNamespace(GetSelection=lambda: index, NOT_FOUND=-1),
        _sound_event_path_field=_Field(),
        _classic_sounds_ticked=lambda: ticked,
    )


def _listen_path(dialog):
    from ui.dialogs.sound_event_files import SoundEventFiles
    files = SoundEventFiles.__new__(SoundEventFiles)
    files.dialog = dialog
    return files.resolve()


def _show(dialog, pack):
    from ui.dialogs.sound_event_files import displayed_path
    return displayed_path(pack, pack, "message_current", "", dialog._classic_sounds_ticked())


def test_listen_plays_the_classic_file_although_the_field_shows_the_current_one(PACK):
    pack = _default_pack(PACK)
    dialog = _fake_dialog(pack, ticked=True)
    # what the window does for an event with no file of its own
    dialog._sound_event_path_field.ChangeValue(
        ss.resolve_sound_event_path(pack, pack, "message_current", ""))
    assert dialog._sound_event_path_field.GetValue()
    assert _listen_path(dialog) == ss.resolve_classic_sound_path(pack, "message_current")


def test_listen_plays_the_current_file_when_the_option_is_off(PACK):
    pack = _default_pack(PACK)
    dialog = _fake_dialog(pack, ticked=False)
    dialog._sound_event_path_field.ChangeValue("whatever is shown")
    assert _listen_path(dialog) == ss.resolve_sound_event_path(pack, pack, "message_current", "")


def test_listen_keeps_the_stored_custom_file_of_the_event(PACK, tmp_path):
    custom = tmp_path / "mine.wav"
    custom.write_bytes(b"RIFF")
    dialog = _fake_dialog(_default_pack(PACK), ticked=True,
                          settings={"default": {"message_current": {"enabled": True, "path": str(custom)}}})
    assert _listen_path(dialog) == str(custom)


def test_ticked_without_the_files_falls_back_to_the_current_sound(PACK):
    # Diagnostic for a saved "on" setting after the files stopped shipping:
    # nothing to play from classic/, so the current sound plays (and so does
    # the program).
    for f in (PACK / ss.CLASSIC_SOUNDS_FOLDER).glob("*.*"):
        if f.suffix != ".md":
            f.unlink()
    pack = _default_pack(PACK)
    assert not ss.classic_sounds_installed(pack)
    assert _listen_path(_fake_dialog(pack, ticked=True)) == \
        ss.resolve_sound_event_path(pack, pack, "message_current", "")


def test_the_field_shows_the_file_that_will_play(PACK):
    pack = _default_pack(PACK)
    shown_on = _show(_fake_dialog(pack, ticked=True), pack)
    shown_off = _show(_fake_dialog(pack, ticked=False), pack)
    assert shown_on == ss.resolve_classic_sound_path(pack, "message_current")
    assert shown_off == ss.resolve_sound_event_path(pack, pack, "message_current", "")
    assert shown_on != shown_off


def test_a_hidden_old_sounds_box_never_counts_as_ticked():
    """WhatsApp-only installs hide the box; a stored "on" must not show classic files."""
    from types import SimpleNamespace
    from ui.dialogs.settings_dialog import SettingsDialog

    def box(shown, enabled=True, value=True):
        return SimpleNamespace(IsShown=lambda: shown, IsEnabled=lambda: enabled,
                               GetValue=lambda: value)

    stub = SimpleNamespace(_classic_sounds_cb=box(shown=False))
    assert SettingsDialog._classic_sounds_ticked(stub) is False
    stub = SimpleNamespace(_classic_sounds_cb=box(shown=True))
    assert SettingsDialog._classic_sounds_ticked(stub) is True
