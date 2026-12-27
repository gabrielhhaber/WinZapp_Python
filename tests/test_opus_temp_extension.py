"""Downloaded audio is saved under the extension its header shows.

Ogg/Opus voice notes and audio statuses go to a .opus temp file, the extension
the bassopus plugin declares; the other containers keep theirs, because the
conversation player's m4a branch and the ffmpeg fallbacks key on it.
"""

import pytest

from core.audio_sniff import audio_temp_extension, status_media_suffix

OPUS = b"OggS" + b"\x00" * 24 + b"OpusHead" + b"\x01\x02"
VORBIS = b"OggS" + b"\x00" * 24 + b"\x01vorbis"


@pytest.mark.parametrize("content, expected", [
    (OPUS, ".opus"),
    (VORBIS, ".ogg"),
    (b"RIFF....WAVEfmt ", ".wav"),
    (b"ID3\x04\x00", ".mp3"),
    (b"\xff\xfb\x90\x00", ".mp3"),
    (b"\x00\x00\x00\x20ftypM4A ", ".m4a"),
])
def test_the_header_decides(content, expected):
    assert audio_temp_extension(content, ".bin") == expected


def test_an_unknown_header_keeps_the_announced_extension():
    assert audio_temp_extension(b"\x00\x01\x02\x03", ".aac") == ".aac"
    assert audio_temp_extension(b"", ".ogg") == ".ogg"


def test_a_status_is_a_video_or_opus_audio():
    assert status_media_suffix("videoMessage") == ".mp4"
    assert status_media_suffix("audioMessage") == ".opus"
