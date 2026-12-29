"""One value for what a suite uses and no file of this repository pins.

    python suite_outside.py wppconnect neonize

prints, for $GITHUB_OUTPUT, `wppconnect_outside=<hash>` and the like, and what went
into each on stderr. It is the other half of a job's inputs (suite_inputs.py): a pass
counts only for the versions it was earned with, so a release that breaks a build is
met by the next commit, and not by whoever is next to touch that part.

It asks for what would be installed now, the way each build asks: a range to its
index, the server's npm packages to npm itself, over the package.json setup_api.py
puts together. The runner's image is the one thing only a runner knows; the workflows
ask one (`images`). What a lock, a hash or a pinned action already fixes is not here,
MSYS2's gcc among it: it comes from the installer the pinned action carries.

No answer means no value, and without a value the job runs and records nothing.
"""
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = "https://raw.githubusercontent.com/actions/{}-versions/main/versions-manifest.json"

#: Published several times a day: WhatsApp Web's documents, data that the installed app
#: renews by itself. No test loads them; the Mac build trims them, and stops when the
#: newest has no document (macos/runtime_prune.py), which the next release a few hours
#: later corrects. Counting it, nothing would be reused.
NOT_COUNTED = {"@wppconnect/wa-version"}


def _json(url):
    with urllib.request.urlopen(url, timeout=60) as answer:
        return json.load(answer)


def _run(command, folder=None):
    run = subprocess.run(command, cwd=folder, capture_output=True, text=True, timeout=300)
    if run.returncode:
        raise RuntimeError(f"{' '.join(command[:3])}: {run.stderr[-2000:]}")
    return run.stdout


def newest(tool, series, manifest=_json):
    """What setup-go and setup-python install for "1.27.x" or "3.13" when the image
    does not carry one."""
    start = re.sub(r"\.x$", "", series) + "."
    versions = [entry["version"] for entry in manifest(MANIFEST.format(tool))
                if entry["version"].startswith(start) and entry["stable"]]
    if not versions:
        raise LookupError(f"no {tool} {series}")
    return [f"{tool}@{max(versions, key=lambda v: [int(n) for n in v.split('.')])}"]


def brew(name, formula=_json):
    found = formula(f"https://formulae.brew.sh/api/formula/{name}.json")
    facts = [f"brew:{name}@{found['versions']['stable']}_{found['revision']}"
             f".{found['bottle']['stable']['rebuild']}"]
    for other in found["dependencies"]:
        facts += brew(other, formula)
    return facts


def pip(platform, *wanted):
    """What pip would install, with everything it needs. Wheels only: nothing of a
    package runs here."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.json"
        _run([sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed", "--quiet",
              "--report", str(report), "--python-version", os.environ["PYTHON_VERSION"],
              "--platform", platform, "--only-binary=:all:", "--target", folder, *wanted])
        found = json.loads(report.read_text(encoding="utf-8"))["install"]
    return [f"pip:{item['metadata']['name']}@{item['metadata']['version']}" for item in found]


def test_tools():
    """requirements-dev.txt has ranges, and pip updates itself before installing."""
    return pip("win_amd64", "-r", str(ROOT / "requirements-dev.txt"), "pip")


def protobuf_plugin():
    """build_neonize.py fixes mypy-protobuf, not what it needs; it generates code."""
    upstream = json.loads((ROOT / "neonize_bridge" / "neonize_upstream.json").read_text(encoding="utf-8"))
    return pip("win_amd64", f"mypy-protobuf=={upstream['toolchain']['mypy_protobuf']}")


def mac_extra() -> list:
    """MAC_EXTRA of build_app.py, read and not imported: it is a program."""
    source = ast.parse((ROOT / "macos" / "build_app.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(node.value) for node in source.body if isinstance(node, ast.Assign)
                and getattr(node.targets[0], "id", "") == "MAC_EXTRA")


def mac_packages():
    """What the app adds to requirements.txt, which fixes everything else a Mac gets
    (tests/test_requirements_in_sync.py), and what pip builds a package without a wheel
    with (PyAudio). The same on both Macs: PyObjC's wheels serve the two."""
    return pip("macosx_15_0_arm64", *mac_extra(), "setuptools", "wheel", "pip")


def locked(lock) -> list:
    """Every package of a package-lock.json, wherever it is placed: where it goes
    depends on the npm that resolves it."""
    names = {(path.rpartition("node_modules/")[2], entry.get("version"))
             for path, entry in lock["packages"].items() if path}
    return [f"npm:{name}@{version}" for name, version in names if name not in NOT_COUNTED]


def server_packages():
    """The WPPConnect Server's packages, resolved without installing them."""
    sys.path.insert(0, str(ROOT))
    import setup_api
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        tag = setup_api.tag_to_install(
            setup_api.homologated_wpp_tag(str(ROOT / "client" / "wpp_minimum_version.txt")))
        _run(["git", "clone", "--quiet", "--depth", "1", "--branch", tag,
              setup_api.WPPCONNECT_REPO, folder])
        setup_api.CLIENT_API_DIR = folder
        setup_api._merge_package_json_dependencies()
        _run([shutil.which("npm"), "install", "--package-lock-only", "--ignore-scripts",
              "--no-audit", "--no-fund", "--legacy-peer-deps"], folder)
        commit = _run(["git", "rev-parse", "HEAD"], folder).strip()     # a tag can move
        lock = json.loads((Path(folder) / "package-lock.json").read_text(encoding="utf-8"))
        return [f"server@{commit}", *locked(lock)]


def go():
    return newest("go", os.environ["GO_VERSION"])


def python():
    return newest("python", os.environ["PYTHON_VERSION"])


#: What each job uses. The names are suite_inputs.py's.
OUTSIDE = {
    "wppconnect": (python, server_packages),
    "neonize": (go, python, test_tools, protobuf_plugin),
    "neonize_dll": (go, python, test_tools, protobuf_plugin, lambda: brew("libmagic")),
    "mac_app": (go, python, server_packages, mac_packages, protobuf_plugin,
                lambda: brew("portaudio")),
}


def value(facts) -> str:
    return hashlib.sha256("\n".join(sorted(set(facts))).encode("utf-8")).hexdigest()[:32]


def main(names) -> None:
    sources = list(dict.fromkeys(source for name in names for source in OUTSIDE[name]))
    # Threads and not a loop: npm takes most of the time, the others wait on it.
    # setup_api prints; stdout is for $GITHUB_OUTPUT.
    out, sys.stdout = sys.stdout, sys.stderr
    with ThreadPoolExecutor(len(sources)) as pool:
        asked = {source: pool.submit(source) for source in sources}
    sys.stdout = out
    for name in names:
        try:
            facts = [fact for source in OUTSIDE[name] for fact in asked[source].result()]
        except Exception as error:      # in doubt the job runs
            # On one line: GitHub obeys a line of the log that begins with "::".
            print(f"{name}: not known ({type(error).__name__}):", *str(error).split(), file=sys.stderr)
            continue
        print(f"::group::{name}: {len(facts)} versions\n" + "\n".join(sorted(set(facts))) + "\n::endgroup::",
              file=sys.stderr)
        print(f"{name}_outside={value(facts)}")


if __name__ == "__main__":
    main(sys.argv[1:])
