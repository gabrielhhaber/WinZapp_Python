"""The bundled BASSOPUS plugin must stay on the 2.4.3 line or newer.

The 2.4.2 build (2021, libOpus 1.3.1) chops the background noise of a
voice message during pauses: it emits short bursts separated by silence
instead of the continuous comfort noise a current libOpus decoder
generates, which the official WhatsApp and VLC both play correctly.
2.4.3.x carries libOpus 1.6.x. Guard the binary so an old copy cannot
creep back in (it once shipped as a 0-byte file).
"""

import pathlib
import re
import struct

ROOT = pathlib.Path(__file__).resolve().parents[1]
DLL = ROOT / "client" / "lib" / "bassopus.dll"


def _file_version(data: bytes) -> tuple:
    marker = "FileVersion".encode("utf-16le")
    at = data.find(marker)
    assert at != -1, "bassopus.dll has no FileVersion resource"
    tail = data[at + len(marker):at + len(marker) + 64]
    text = tail.decode("utf-16le", errors="ignore")
    match = re.search(r"\d+(?:\.\d+)+", text)
    assert match, "bassopus.dll FileVersion is not a version number"
    return tuple(int(part) for part in match.group().split("."))


def test_bassopus_is_x64_and_not_empty():
    data = DLL.read_bytes()
    assert len(data) > 10_000
    assert data[:2] == b"MZ"
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_offset:pe_offset + 4] == b"PE\x00\x00"
    machine = struct.unpack_from("<H", data, pe_offset + 4)[0]
    assert machine == 0x8664  # x86-64, matching the shipped client


def test_bassopus_is_2_4_3_or_newer():
    version = _file_version(DLL.read_bytes())
    assert version >= (2, 4, 3), f"bassopus.dll is {version}, need >= (2, 4, 3)"
