"""Pick the temp-file extension a downloaded audio is saved under.

Voice notes and audio statuses arrive as Ogg/Opus. They are written to a temp
file with the extension the bassopus plugin declares (.opus) rather than .ogg,
so the file name says what it holds. BASS itself picks the decoder from the
content, so the extension is a label, not what makes Opus play; the m4a
branch of the conversation player and the ffmpeg fallbacks key on it, which
is why every other container keeps its own.
"""


def audio_temp_extension(content: bytes, fallback: str) -> str:
    """The extension for decrypted audio `content`, sniffed from its header.

    `fallback` is the extension the message announced, used when the header
    matches none of the known containers."""
    if content.startswith(b"RIFF"):
        return ".wav"
    if content.startswith(b"ID3") or content[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    if b"ftyp" in content[:32]:
        return ".m4a"
    if content.startswith(b"OggS"):
        return ".opus" if b"OpusHead" in content[:64] else ".ogg"
    return fallback


def status_media_suffix(msg_type: str) -> str:
    """The temp-file suffix of a status' media: video or Opus audio."""
    return ".mp4" if msg_type == "videoMessage" else ".opus"
