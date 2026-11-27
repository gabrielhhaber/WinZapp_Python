"""The "Use old WhatsApp sounds (2016)" option: the classic/ files in the
default pack, the events they replace, and how a WhatsApp-only sound
install (core/sound_selection) treats them.
"""
import hashlib
import os
import shutil
from pathlib import Path

from core import sound_selection as sel
from core import sound_system as ss

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "client" / "sounds" / "default"


def _default_pack(folder=PACK):
    pack = ss._load_pack("default", str(folder))
    assert pack is not None
    return pack


def test_every_classic_file_is_in_the_pack():
    names = list(ss.CLASSIC_EVENT_FILES.values()) + list(ss.CLASSIC_ONLY_EVENT_FILES.values())
    for name in names:
        assert (PACK / ss.CLASSIC_SOUNDS_FOLDER / name).is_file(), name


def test_the_classic_files_are_the_unmodified_apk_sounds():
    # SHA-256 of the files as extracted from WhatsApp Messenger 2.16.318
    # (Android) res/raw/ — see classic/SOURCE.md for the full provenance.
    expected = {
        "incomingshort.m4a": "eba82c7a630c6b8e60e4cdf055df6c92407f662c5c174cae49a50ccc968713e8",
        "voice_note_start.wav": "cc41879369bdb9d3991f55ed95b875d8a7fa5a9ce1620c2bcf0c43803e9b92cb",
        "voice_note_stop.wav": "260929115102d29760c8f8b60f2cb87f715b2ac2779303fbab4cc84134b17589",
        "voice_note_error.wav": "6f0763510a5bee1f549e05a9c126e280cd7415b6cdacd51b186776899e1f9f68",
    }
    for name, digest in expected.items():
        data = (PACK / ss.CLASSIC_SOUNDS_FOLDER / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, name


def test_the_option_covers_exactly_the_2016_events():
    # Received messages (open conversation, another conversation, background),
    # the recording start, the send moment — which 2016 played the stop
    # sound for, there being no separate "voice note sent" tone then — and
    # discarding a recording, which gets the error sound, the 2016 set's
    # only "negative" one (it has no cancel tone of its own). The
    # text-message send sound is NOT here: 2016's is identical to the
    # current one, so there was nothing to replace.
    assert sorted(ss.CLASSIC_EVENT_FILES) == [
        "message_background",
        "message_current",
        "message_foreground",
        "voicemsg_discard",
        "voicemsg_send",
        "voicemsg_startrecording",
    ]
    assert sorted(ss.CLASSIC_ONLY_EVENT_FILES) == ["voicemsg_errorrecording"]


def test_resolution_finds_the_file_and_ignores_unmapped_events():
    pack = _default_pack()
    path = ss.resolve_classic_sound_path(pack, "message_current")
    assert path and os.path.isfile(path) and path.endswith("incomingshort.m4a")
    assert ss.resolve_classic_sound_path(pack, "message_sent") == ""
    assert ss.resolve_classic_sound_path(None, "message_current") == ""


def test_resolution_falls_back_once_a_whatsapp_only_install_pruned(tmp_path):
    shutil.copytree(PACK, tmp_path / "default")
    sel.prune_to_whatsapp(str(tmp_path))
    pruned = _default_pack(tmp_path / "default")
    assert ss.resolve_classic_sound_path(pruned, "message_current") == ""


def test_a_whatsapp_only_install_leaves_the_classic_sounds_out():
    assert not sel.is_whatsapp_original("classic/incomingshort.m4a")
    assert not sel.is_whatsapp_original("classic/voice_note_start.wav")
    assert not sel.is_whatsapp_original("classic/voice_note_stop.wav")
    assert not sel.is_whatsapp_original("classic/voice_note_error.wav")
    # The provenance note is not a sound, so it stays either way.
    assert sel.is_whatsapp_original("classic/SOURCE.md")


def test_classic_sounds_installed_reports_the_full_set():
    assert ss.classic_sounds_installed(_default_pack())
    assert not ss.classic_sounds_installed(None)


def test_classic_sounds_installed_false_once_pruned(tmp_path):
    shutil.copytree(PACK, tmp_path / "default")
    sel.prune_to_whatsapp(str(tmp_path))
    assert not ss.classic_sounds_installed(_default_pack(tmp_path / "default"))
