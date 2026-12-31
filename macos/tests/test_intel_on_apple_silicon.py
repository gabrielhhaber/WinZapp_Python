"""An Intel build on an Apple Silicon Mac: what runs without Apple's translation
(macos/intel_on_apple_silicon.sh, winzapp_tools/rosetta.py) still builds for Intel."""

import os
import platform
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT]

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS build")

from winzapp_tools import rosetta  # noqa: E402


def _said(*command, **kw):
    return subprocess.run(list(command), capture_output=True, text=True, check=True, **kw).stdout.strip()


@pytest.mark.skipif(sys.platform == "darwin" and subprocess.run(
    ["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True).stdout.strip() != "1",
    reason="an Apple Silicon Mac")
def test_the_tools_it_leaves_in_the_path_run_and_compile_for_intel(tmp_path):
    names = {name: str(tmp_path / name) for name in ("GITHUB_PATH", "GITHUB_ENV")}
    # No library named: nothing is downloaded and nothing written outside tmp_path.
    _said("bash", os.path.join(ROOT, "macos", "intel_on_apple_silicon.sh"),
          env=dict(os.environ, RUNNER_TEMP=str(tmp_path), **names))
    tools = (tmp_path / "GITHUB_PATH").read_text().strip()
    source = tmp_path / "x.c"
    source.write_text("int x(void) { return 1; }\n")
    for compiler in ("cc", "clang"):
        assert _said(os.path.join(tools, compiler), "-dumpmachine").startswith("x86_64-apple-darwin")
        library = str(tmp_path / f"{compiler}.dylib")
        _said(os.path.join(tools, compiler), "-shared", "-o", library, str(source))
        assert _said(os.path.join(tools, "lipo"), "-archs", library) == "x86_64"
        _said(os.path.join(tools, "install_name_tool"), "-id", "/x.dylib", library)
        _said(os.path.join(tools, "codesign"), "--force", "--sign", "-", library)
    assert all(os.path.isfile(os.path.join("/usr/bin", name)) for name in os.listdir(tools))


@pytest.mark.skipif(not (sys.platform == "darwin" and rosetta.python_can_be_native()),
                    reason="an Intel process on Apple Silicon")
def test_a_native_process_of_the_same_python():
    assert platform.machine() == "x86_64"
    asked = [sys.executable, "-c", "import platform; print(platform.machine())"]
    assert _said(*rosetta.native(asked)) == "arm64"
