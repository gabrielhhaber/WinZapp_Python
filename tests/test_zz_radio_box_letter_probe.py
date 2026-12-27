"""TEMPORARY, removed in the next commit: records what Windows does with
Alt+letter on a radio box, with wxPython 4.4.0 and 4.2.4. CI only: the module
carries the wxgui marker, and the script part refuses to run anywhere else."""
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

import pytest

pytestmark = [pytest.mark.wxgui, pytest.mark.skipif(sys.platform != "win32", reason="Windows")]


def _uv(*extra):
    return ["uv", "run", "--no-project", "--python", "3.13", *extra, "python", os.path.abspath(__file__)]


def test_probe():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("CI only")
    out = ""
    for command in ([sys.executable, os.path.abspath(__file__)], _uv("--with", "wxpython==4.2.4")):
        done = subprocess.run(command, capture_output=True, text=True, timeout=400)
        out += done.stdout + done.stderr[-600:] + "\n"
    pytest.fail("PROBE\n" + out, pytrace=False)


def main():
    import wx
    user32, comctl = ctypes.WinDLL("user32"), ctypes.WinDLL("comctl32")
    LRESULT = ctypes.c_ssize_t
    user32.GetFocus.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    SUB = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                             ctypes.c_size_t, ctypes.c_size_t)
    comctl.SetWindowSubclass.argtypes = [wintypes.HWND, SUB, ctypes.c_size_t, ctypes.c_size_t]
    comctl.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    comctl.DefSubclassProc.restype = LRESULT
    names = {0x87: "GETDLGCODE", 7: "SETFOCUS", 8: "KILLFOCUS", 0xF5: "BM_CLICK", 0x0D: "GETTEXT",
             0x106: "SYSCHAR", 0x201: "LBUTTONDOWN"}
    app = wx.App()

    def text(hwnd):
        buffer = ctypes.create_unicode_buffer(64)
        user32.SendMessageW(hwnd, 0x0D, 64, buffer)
        return buffer.value

    def run(name, code=None, no_parent=False, static=None, start="before", selected=2, letter="b", real=False):
        dialog = wx.Dialog(None, title="Probe")
        panel = wx.Panel(dialog)
        before = wx.TextCtrl(panel, value="(before)")
        if static == "sibling":
            wx.StaticText(panel, label="&Background", size=(0, 0))
        caption = "Background content" if static else "&Background content"
        box = wx.RadioBox(panel, label=caption, choices=["All", "Some", "None"])
        if static == "child":
            child = wx.StaticText(box, label="&Background", size=(0, 0))
            user32.SetWindowPos(child.GetHandle(), 0, 0, 0, 0, 0, 0x13)
        wx.StaticText(panel, label="&Next field")
        after = wx.TextCtrl(panel, value="(after)")
        events, seen, hooks, keep = [], [], [], []
        box.Bind(wx.EVT_RADIOBOX, lambda e: events.append(e.GetSelection()))
        dialog.Bind(wx.EVT_CHAR_HOOK, lambda e: (hooks.append((e.GetKeyCode(), e.AltDown())), e.Skip()))
        sizer = wx.BoxSizer(wx.VERTICAL)
        for control in panel.GetChildren():
            sizer.Add(control)
        panel.SetSizerAndFit(sizer)
        dialog.Fit()
        frame = box.GetHandle()
        if no_parent:
            user32.SetWindowLongW(frame, -20, user32.GetWindowLongW(frame, -20) & ~0x10000)
        dialog.Show()
        box.SetSelection(selected)
        {"before": before, "after": after, "box": box}[start].SetFocus()

        def watch(who, answer):
            @SUB
            def procedure(hwnd, message, wparam, lparam, _id, _data):
                result = comctl.DefSubclassProc(hwnd, message, wparam, lparam)
                if message == 0x87 and answer is not None:
                    result = answer
                if message in names:
                    seen.append(f"{who}.{names[message]}" + (f"={result:#x}" if message == 0x87 else ""))
                return result
            keep.append(procedure)
            return procedure
        comctl.SetWindowSubclass(frame, watch("frame", code), 9, 0)
        user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowExW.restype = wintypes.HWND
        for option in ("All", "Some", "None"):
            hwnd = (user32.FindWindowExW(frame, None, None, option)
                    or user32.FindWindowExW(panel.GetHandle(), None, None, option))
            if hwnd:
                comctl.SetWindowSubclass(hwnd, watch(option, None), 9, 0)
        comctl.SetWindowSubclass(after.GetHandle(), watch("after", None), 9, 0)
        origin = text(user32.GetFocus())
        seen.clear()
        if real:
            wx.UIActionSimulator().Char(ord(letter.upper()), wx.MOD_ALT)
        else:
            user32.PostMessageW(user32.GetFocus(), 0x106, ord(letter), 0x20000001)
        loop = wx.GUIEventLoop()
        active = wx.EventLoopActivator(loop)
        for _ in range(4 if real else 1):
            for _ in range(200):
                if not loop.Pending():
                    break
                loop.Dispatch()
            if real:
                wx.MilliSleep(50)
        del active
        trail = list(seen)
        print(f"{name:34} {origin} -> {text(user32.GetFocus())!r} sel {selected}->{box.GetSelection()} "
              f"events={events} hooks={hooks}\n      {' '.join(trail)[:500]}", flush=True)
        dialog.Destroy()
        app.ProcessPendingEvents()

    variants = [
        ("plain", {}), ("plain, from after", dict(start="after")), ("plain, from box", dict(start="box")),
        ("other letter, from before", dict(letter="n")), ("other letter, from box", dict(letter="n", start="box")),
        ("real key", dict(real=True)), ("real key, from after", dict(real=True, start="after")),
        ("real key, other letter", dict(real=True, letter="n")),
        ("static beside", dict(static="sibling")), ("static beside, from after", dict(static="sibling", start="after")),
        ("static beside, from box", dict(static="sibling", start="box")),
        ("static beside, real key", dict(static="sibling", real=True)),
        ("static inside", dict(static="child")), ("static inside, from after", dict(static="child", start="after")),
        ("not a parent", dict(no_parent=True))]
    for code in (0, 0x100, 0x2000, 0x2040, 0x40, 0x2100, 0x80):
        variants.append((f"code {code:#x}", dict(code=code)))
        variants.append((f"code {code:#x}, not a parent", dict(code=code, no_parent=True)))
    name, options = variants[int(sys.argv[1])]
    run(name, **options)
    os._exit(0)


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("CI only: this opens windows")
    if len(sys.argv) > 1:
        main()
    else:
        import importlib.metadata
        print("==== wxPython", importlib.metadata.version("wxPython"), flush=True)
        for index in range(29):
            one = subprocess.run([sys.executable, os.path.abspath(__file__), str(index)],
                                 capture_output=True, text=True, timeout=60)
            print(one.stdout.rstrip() or f"variant {index}: no output", end="", flush=True)
            print(f"  [exit {one.returncode}] {one.stderr[-300:]}" if one.returncode else "", flush=True)
