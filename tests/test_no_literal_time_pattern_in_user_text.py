"""A date or a clock time that people read is never written with a pattern of its own.

core/locale_format.py follows the Windows Regional format; a window, a menu or the
status bar that calls strftime with a pattern written in the code shows the wrong
format as soon as Windows is set to another one. A technical text may keep a fixed
pattern (a file name, a line of the log): it goes into TECHNICAL below, with its
reason, so that a new one is a decision someone made and not an accident. An
entry is one pattern in one file, never a whole file: a second pattern in the same
file is found again.

The scan is of the syntax tree, not of the lines: a call split over several lines
and an f-string are found, and a docstring, a comment or a parse of a fixed
text (strptime) is not reported.

Only what is written for people is scanned: client/ui, client/main_window and the
status bar. core/ may keep technical patterns (the log, the database, an export
format) and is left alone."""

import ast
import re
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "client"
SCANNED = [CLIENT / "ui", CLIENT / "main_window", CLIENT / "core" / "status_bar.py"]

#: (file relative to client/, text of the pattern): why it is not shown to the person.
TECHNICAL = {
    ("ui/conversation_panel/media_files.py", "%Y%m%d_%H%M%S"): "the name of a file that is saved",
    ("main_window/conversation_sync.py", "%Y-%m-%d %H:%M"): "a line of the log",
    ("main_window/session_lifecycle.py", "%Y-%m-%d %H:%M:%S"): "a line of the log",
}

# A clock pattern: an hour and a minute directive together.
CLOCK = re.compile(r"%[HIkl].*%M")
# The name a pattern is kept under: fmt, format, pattern (date_fmt, self._time_format, ...).
PATTERN_NAME = re.compile(r"(fmt|format|pattern)", re.IGNORECASE)


def _files():
    for entry in SCANNED:
        yield from ([entry] if entry.is_file() else sorted(entry.rglob("*.py")))


def _text(node):
    """The literal text of a pattern argument (an f-string without its fields), or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value for part in node.values if isinstance(part, ast.Constant))
    return None


def _target_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def offenders(source, name="<source>"):
    """(name, line, pattern) of each strftime call with a literal pattern, and of each
    clock pattern kept under a name such as date_fmt or time_format, in *source*."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "strftime" and node.args:
            pattern = _text(node.args[0])
            if pattern is not None:
                found.add((name, node.lineno, pattern))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            pattern = _text(node.value)
            if pattern and CLOCK.search(pattern) and any(PATTERN_NAME.search(_target_name(t)) for t in targets):
                found.add((name, node.lineno, pattern))
    return sorted(found)


def unexplained(source, name, technical=TECHNICAL):
    """What *source* writes with a pattern of its own and TECHNICAL does not explain."""
    return [f"{name}:{line} {pattern!r}" for _, line, pattern in offenders(source, name)
            if (name, pattern) not in technical]


def test_no_window_menu_or_status_bar_text_uses_a_literal_time_pattern():
    new = []
    for path in _files():
        name = path.relative_to(CLIENT).as_posix()
        new += unexplained(path.read_text(encoding="utf-8"), name)
    assert not new, (
        "Show a date or an hour through core.locale_format (moment_text, date_text), or, for a "
        "technical text (a file name, the log), add it to TECHNICAL with its reason: " + ", ".join(new))


def test_every_technical_pattern_is_still_used():
    """An entry that no longer matches anything is removed with the code it excused."""
    seen = set()
    for path in _files():
        name = path.relative_to(CLIENT).as_posix()
        seen |= {(name, pattern) for _, _, pattern in offenders(path.read_text(encoding="utf-8"), name)}
    assert set(TECHNICAL) <= seen, sorted(set(TECHNICAL) - seen)


# ---- the rule itself: what it reports ----------------------------------------------

def test_a_literal_pattern_handed_to_strftime_is_reported():
    assert offenders('x.strftime("%H:%M")') == [("<source>", 1, "%H:%M")]
    assert offenders("time.strftime('%Y-%m-%d')") == [("<source>", 1, "%Y-%m-%d")]
    assert offenders("when.strftime(\n    f'%d/%m/%Y {tag}')") == [("<source>", 1, "%d/%m/%Y ")]


def test_a_clock_pattern_kept_under_a_name_of_its_own_is_reported():
    assert offenders("TIME_FORMAT = '%I:%M %p'") == [("<source>", 1, "%I:%M %p")]
    assert offenders("self._time_fmt = '%H:%M'") == [("<source>", 1, "%H:%M")]
    assert offenders("fmt: str = '%H.%M'") == [("<source>", 1, "%H.%M")]


# ---- the rule itself: what it lets pass (no false reports) --------------------------

def test_the_pattern_of_the_formatter_passes():
    assert offenders("x.strftime(date_fmt)\ny = moment_text(t, ts)\nz = f'{count} items'") == []
    assert offenders("x.strftime(self._formats[0])") == []


def test_a_docstring_a_comment_and_a_message_that_name_a_pattern_pass():
    assert offenders('def f():\n    """Written as %H:%M by the Regional format."""') == []
    assert offenders("# the time is read as %H:%M\nx = 1") == []
    assert offenders("example = 'Type the time like 17:05 (%H:%M)'") == []         # not kept under a pattern name


def test_reading_a_fixed_text_passes():
    assert offenders("datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')") == []


def test_a_number_that_is_not_a_clock_passes():
    assert offenders("x = '%d items, %s'") == [] and offenders("progress_format = '%d%%'") == []


# ---- the rule itself: what TECHNICAL excuses, exactly -------------------------------

def test_a_technical_pattern_is_excused_only_in_its_own_file_and_only_that_pattern():
    technical = {("main_window/a.py", "%Y-%m-%d %H:%M"): "a line of the log"}
    source = "x.strftime('%Y-%m-%d %H:%M')"
    assert unexplained(source, "main_window/a.py", technical) == []
    assert unexplained(source, "main_window/b.py", technical) == ["main_window/b.py:1 '%Y-%m-%d %H:%M'"]
    assert unexplained("x.strftime('%H:%M')", "main_window/a.py", technical) == ["main_window/a.py:1 '%H:%M'"]
    assert unexplained(source + "\ny.strftime('%d/%m/%Y')", "main_window/a.py", technical) == [
        "main_window/a.py:2 '%d/%m/%Y'"]
