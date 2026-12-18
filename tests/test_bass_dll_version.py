"""The bundled BASS core must stay on the 2.4.18 line or newer.

sound_lib 0.83 ships bass.dll 2.4.16 (2021). The updated bassopus.dll
2.4.3.4 belongs to the BASS 2.4.18 generation: with the old core the
plugin loads and registers *.opus, yet stream creation still fails
with error 41, voice notes fall back to ffmpeg->WAV and the
background noise chops in pauses. client/lib/bass.dll is the official
Un4seen x64 build; the build copies client/lib over the sound_lib
DLLs in staging lib/, and sound_system points sound_lib at that
folder before importing it. Guard the binary so an old copy cannot
creep back in.
"""

import pathlib
import re
import struct

ROOT = pathlib.Path(__file__).resolve().parents[1]
DLL = ROOT / "client" / "lib" / "bass.dll"


def _file_version(data: bytes) -> tuple:
    marker = "FileVersion".encode("utf-16le")
    at = data.find(marker)
    assert at != -1, "bass.dll has no FileVersion resource"
    tail = data[at + len(marker):at + len(marker) + 64]
    text = tail.decode("utf-16le", errors="ignore")
    match = re.search(r"\d+(?:\.\d+)+", text)
    assert match, "bass.dll FileVersion is not a version number"
    return tuple(int(part) for part in match.group().split("."))


def test_bass_dll_is_x64_and_not_empty():
    data = DLL.read_bytes()
    assert len(data) > 10_000
    assert data[:2] == b"MZ"
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_offset:pe_offset + 4] == b"PE\x00\x00"
    machine = struct.unpack_from("<H", data, pe_offset + 4)[0]
    assert machine == 0x8664  # x86-64, matching the shipped client


def test_bass_dll_is_2_4_18_or_newer():
    version = _file_version(DLL.read_bytes())
    assert version >= (2, 4, 18), f"bass.dll is {version}, need >= (2, 4, 18)"
