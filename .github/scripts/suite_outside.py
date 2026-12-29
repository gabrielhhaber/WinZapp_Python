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

#: Published several times a day: WhatsApp Web's documents, data that no test loads
#: and that the installed app renews by itself. Counting it, nothing would be reused.
NOT_COUNTED = {"@wppconnect/wa-version"}


def _json(url):
    with urllib.request.urlopen(url, timeout=60) as answer:
        return json.load(answer)


def _run(command, folder=None):
    run = subprocess.run(command, cwd=folder, capture_output=True, text=True, timeout=300)
    if run.returncode:
        raise RuntimeError(f"{' '.join(command[:3])}: {run.stderr[-2000:]}")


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


def test_tools():
    """requirements-dev.txt has ranges, and pip updates itself before installing."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.json"
        _run([sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed", "--quiet",
              "--report", str(report), "--python-version", os.environ["PYTHON_VERSION"],
              "--platform", "win_amd64", "--only-binary=:all:", "--target", folder,
              "-r", str(ROOT / "requirements-dev.txt"), "pip"])
        found = json.loads(report.read_text(encoding="utf-8"))["install"]
    return [f"pip:{item['metadata']['name']}@{item['metadata']['version']}" for item in found]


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
        return locked(json.loads((Path(folder) / "package-lock.json").read_text(encoding="utf-8")))


def go():
    return newest("go", os.environ["GO_VERSION"])


def python():
    return newest("python", os.environ["PYTHON_VERSION"])


#: What each job uses. The names are suite_inputs.py's.
OUTSIDE = {
    "wppconnect": (python, server_packages),
    "neonize": (go, python, test_tools),
    "neonize_dll": (go, python, test_tools, lambda: brew("libmagic")),
    "mac_app": (go, python, server_packages, lambda: brew("portaudio")),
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
            print(f"{name}: not known ({type(error).__name__}): {error}", file=sys.stderr)
            continue
        print(f"::group::{name}: {len(facts)} versions\n" + "\n".join(sorted(set(facts))) + "\n::endgroup::",
              file=sys.stderr)
        print(f"{name}_outside={value(facts)}")


if __name__ == "__main__":
    main(sys.argv[1:])
