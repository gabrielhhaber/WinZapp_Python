"""Regression test for issue #104: the latest alpha crashed on startup with

    TypeError: _SilenceableVoiceButtonAccessible.__init__() missing 1
    required positional argument: 'main_window'

ui/accessible.py's AccessibleSendVoiceMessage/AccessibleDiscardVoiceMessage
were changed to require a main_window argument (the silence-while-recording
fix — blanking the button's accessible name while Settings > Conteúdo
Falado's "silence while recording" toggle is on). conversations.py's two
call sites were updated at the time; status_panel.py's two call sites
(StatusPanel's own voice-post recorder, a second, independent instance of
the same Discard/Send buttons) were missed, so pairing an account and
opening the Status tab's voice recorder crashed the whole app on startup —
main.py's __init__ chain calls status_panel.py's init_UI() unconditionally.

Rather than pinning just those two call sites (which would only catch a
regression of this exact bug, not the general class of bug), this walks
every `<widget>.SetAccessible(<SomeAccessibleClass>(...))` call across the
UI modules that construct the Accessible inline, and checks that the call's
argument count actually binds to that class's own __init__ signature — so
the next time an Accessible subclass's constructor changes, a call site
that wasn't updated fails a test instead of only surfacing as a startup
crash report from a user.
"""

import ast
import inspect
from pathlib import Path

import wx

import status_panel
import ui.accessible as accessible_module
import ui.conversations
import ui.dialogs.ai_result_dialog
import ui.dialogs.incoming_call
import ui.media_viewer
from tests.god_modules import conversations_modules, main_window_modules, status_panel_modules

ROOT = Path(__file__).resolve().parents[1]

# Every UI module that wires up an Accessible via SetAccessible(SomeClass(...)).
# Paired with the already-imported module so a class defined locally (e.g.
# conversations.py's own _FocusedTransferGaugeAccessible) resolves too, not
# only classes shared from ui.accessible.
FILES = (
    ("client/ui/conversations.py", ui.conversations),
    ("client/status_panel.py", status_panel),
    ("client/ui/media_viewer.py", ui.media_viewer),
    ("client/ui/dialogs/incoming_call.py", ui.dialogs.incoming_call),
    ("client/ui/dialogs/ai_result_dialog.py", ui.dialogs.ai_result_dialog),
    # ConversationsPanel, ArchivedConversationsPanel and MainWindow are split
    # over these packages; every module in them is walked, each paired with
    # itself so a class local to it (transfer_gauge.py's
    # _FocusedTransferGaugeAccessible) resolves.
    *(
        (f"client/{mod.__name__.replace('.', '/')}.py", mod)
        for mod in (conversations_modules()[1:] + main_window_modules()[1:]
                    + status_panel_modules()[1:])
    ),
)


def test_the_split_packages_are_walked():
    """The generator above must not come back empty: the archived panel's
    search field and the transfer gauge wire their Accessible there."""
    walked = {rel for rel, _ in FILES}
    assert "client/ui/conversation_panel/archived_panel.py" in walked
    assert "client/ui/conversation_panel/transfer_gauge.py" in walked


def _setaccessible_construction_calls(rel_path):
    """Yield (lineno, class_name, positional_arg_count, keyword_names) for
    every `X.SetAccessible(ClassName(...))` call in the file at rel_path."""
    src = (ROOT / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=rel_path)
    for node in ast.walk(tree):
        inner = _constructed_accessible(node)
        if inner is not None:
            kwnames = tuple(kw.arg for kw in inner.keywords if kw.arg)
            yield node.lineno, inner.func.id, len(inner.args), kwnames


def _is_annotation(node):
    """`annotate_shortcut(<widget>, ...)`: the shortcut-only classes are no
    longer installed but handed to ui.shortcut_annotation."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "annotate_shortcut" and len(node.args) == 2)


def _constructed_accessible(node):
    """The `ClassName(...)` call inside `X.SetAccessible(ClassName(...))` or
    `annotate_shortcut(X, ClassName(...))`, else None."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "SetAccessible" and len(node.args) == 1):
        inner = node.args[0]
    elif _is_annotation(node):
        inner = node.args[1]
    else:
        return None
    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name):
        return inner
    return None


def _annotated_classes():
    """(rel_path, lineno, class) of every annotate_shortcut(X, ClassName(...))."""
    for rel_path, module in FILES:
        path = ROOT / rel_path
        if not path.is_file():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=rel_path)):
            if _is_annotation(node):
                inner = _constructed_accessible(node)
                assert inner is not None, f"{rel_path}:{node.lineno}: not a class call"
                cls = (getattr(accessible_module, inner.func.id, None)
                       or getattr(module, inner.func.id, None))
                yield rel_path, node.lineno, cls


def test_an_annotated_class_answers_the_shortcut_and_nothing_else():
    """The annotation carries the keyboard shortcut only. A class that also
    names the control or gives it a state would lose that silently, so it has
    to stay on SetAccessible()."""
    found = list(_annotated_classes())
    assert len(found) >= 20, "the annotate_shortcut(...) call sites were not found"
    problems = []
    for rel_path, lineno, cls in found:
        if not isinstance(cls, type):
            problems.append(f"{rel_path}:{lineno}: unknown class")
            continue
        answers = {name for klass in cls.__mro__ if klass.__module__ != "wx._core"
                   and klass is not object for name in vars(klass)
                   if name.startswith(("Get", "Do", "Hit", "Navigate", "Select"))}
        if answers != {"GetKeyboardShortcut"}:
            problems.append(f"{rel_path}:{lineno}: {cls.__name__} answers {sorted(answers)}")
    assert not problems, "\n".join(problems)


def test_the_live_controls_keep_their_accessible():
    """The controls whose name, value or state is worked out on the spot."""
    source = (ROOT / "client/ui/conversations.py").read_text(encoding="utf-8")
    for expected in ("self.audio_slider.SetAccessible(AccessibleAudioSlider(self))",
                     "AccessibleDiscardVoiceMessage(self.main_window, self._discard_voice_btn)",
                     "AccessiblePauseResumeRecording(self.main_window, self._pause_resume_btn)",
                     "AccessibleSendVoiceMessage(self.main_window, self._send_voice_btn)"):
        assert expected in source, expected


def test_the_messages_list_is_named_by_annotation():
    """A screen reader asks a list its role and name again for every row, so
    the list carries no wx.Accessible. The annotation carries the name only:
    its class may answer the name, plus the role the plain control has anyway
    (tests/test_shortcut_annotation.py reads both back from Windows)."""
    source = (ROOT / "client/ui/conversations.py").read_text(encoding="utf-8")
    assert "accessible = AccessibleMessagesListControl(label)" in source
    assert "annotate_name(control, accessible)" in source
    assert "control.SetAccessible(accessible)" not in source
    answers = {name for name in vars(accessible_module.AccessibleMessagesListControl)
               if name.startswith(("Get", "Do", "Hit", "Navigate", "Select"))}
    assert answers == {"GetName", "GetRole"}


def test_every_setaccessible_construction_matches_its_class_signature():
    problems = []
    checked = 0
    for rel_path, module in FILES:
        if not (ROOT / rel_path).is_file():
            continue
        for lineno, cls_name, n_args, kwnames in _setaccessible_construction_calls(rel_path):
            cls = getattr(accessible_module, cls_name, None) or getattr(module, cls_name, None)
            if cls is None or not isinstance(cls, type):
                problems.append(
                    f"{rel_path}:{lineno}: {cls_name} is not a class in "
                    f"ui.accessible or in {module.__name__}"
                )
                continue
            checked += 1
            if cls.__init__ is wx.Accessible.__init__:
                # No Python-defined __init__ anywhere in the MRO: it takes
                # whatever bare wx.Accessible() takes, i.e. nothing.
                # wx.Accessible is a SWIG-wrapped extension type, so
                # inspect.signature() can't introspect its own __init__
                # directly (raises ValueError, not TypeError).
                if n_args or kwnames:
                    problems.append(
                        f"{rel_path}:{lineno}: {cls_name}(...) called with "
                        f"{n_args} positional arg(s) {kwnames}, but {cls_name} "
                        f"defines no __init__ of its own (expects no arguments)"
                    )
                continue
            try:
                inspect.signature(cls.__init__).bind(
                    None, *([None] * n_args), **{k: None for k in kwnames}
                )
            except TypeError as exc:
                problems.append(
                    f"{rel_path}:{lineno}: {cls_name}(...) called with "
                    f"{n_args} positional arg(s) {kwnames} does not match "
                    f"its constructor — {exc}"
                )

    assert checked > 0, "no SetAccessible(...) construction calls were found — check FILES/the AST walk"
    assert not problems, "\n".join(problems)
