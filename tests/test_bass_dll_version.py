"""The bundled BASS core must stay on the 2.4.18 line or newer.

sound_lib 0.83 ships bass.dll 2.4.16 (2021); the updated bassopus.dll
2.4.3 belongs to the BASS 2.4.18 generation. client/lib/bass.dll is the
official Un4seen x64 build (Authenticode signer Un4seen Developments
Ltd). build.py stages it over sound_lib's copy in the installer's lib/
folder, and sound_system points sound_lib at that folder before
importing it. Guard the binary so an old copy cannot creep back in,
and the build step so the binary actually ships.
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


# --- build.py ships it --------------------------------------------------------
# build.py is read by AST: importing it downloads native assets.

import ast
import os
import shutil

BUILD = ROOT / "build.py"


def _build_tree():
    return ast.parse(BUILD.read_text(encoding="utf-8"))


def _stage_function():
    tree = _build_tree()
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "stage_bundled_bass_core")
    namespace = {"os": os, "shutil": shutil}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "build.py", "exec"), namespace)
    return namespace["stage_bundled_bass_core"]


def test_staging_puts_client_lib_bass_over_sound_libs(tmp_path):
    client = tmp_path / "client"
    (client / "lib").mkdir(parents=True)
    (client / "lib" / "bass.dll").write_bytes(b"2.4.18")
    lib = tmp_path / "staging_lib"
    lib.mkdir()
    (lib / "bass.dll").write_bytes(b"2.4.16")
    assert _stage_function()(str(client), str(lib)) is True
    assert (lib / "bass.dll").read_bytes() == b"2.4.18"


def test_staging_without_client_lib_bass_keeps_sound_libs(tmp_path):
    lib = tmp_path / "staging_lib"
    lib.mkdir()
    (lib / "bass.dll").write_bytes(b"2.4.16")
    assert _stage_function()(str(tmp_path / "client"), str(lib)) is False
    assert (lib / "bass.dll").read_bytes() == b"2.4.16"


def test_assemble_staging_stages_it_after_sound_libs_dlls():
    tree = _build_tree()
    assemble = next(n for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == "assemble_staging")
    source = ast.get_source_segment(BUILD.read_text(encoding="utf-8"), assemble)
    stage = source.index("stage_bundled_bass_core(CLIENT_DIR, lib_dir)")
    assert source.index("os.listdir(SOUND_LIB_X64)") < stage
    assert source.index("os.listdir(AO2_LIB)") < stage
