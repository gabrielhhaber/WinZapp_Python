# Who answers a screen reader for a button

`client/ui/system_accessible.py`. Windows only, and only with a wxWidgets that
makes accessibility objects of its own (wxPython 4.3 and later).

## The problem

A screen reader asks a control for its accessibility object with the message
`WM_GETOBJECT`. When the answer is "none", Windows builds a standard object on
the reader's side, which reads the control with plain messages. When the control
has an object, every question (name, role, state...) is a COM call into WinZapp.

wxWidgets makes such an object for check boxes and radio buttons since 3.3.2 and
for every button since 3.3.4. It exists for owner-drawn boxes, which WinZapp
never has (`core/appearance.py`), and to name a button without a label after its
tooltip. `ui/shortcut_annotation.py` had taken WinZapp's own objects off the
buttons for the same reason: Tab was slower with them.

`CreateAccessible` is virtual in wx, but overriding it in Python does nothing in
the official wheels: `etgtools/tweaker_tools.py` declares it only when the code
is generated on Windows, and the release is generated on Linux.

## What is done

A window subclass answers `WM_GETOBJECT` for `OBJID_CLIENT` with 0, before wx
sees it, and passes everything else on. It is 26 bytes of x86-64 code, not a
Python callback, because a callback runs for every message of the control and
waits for the interpreter lock each time.

Time for one focus' worth of questions (two objects, 30 calls) from another
process to a button in a hidden window, wxPython 4.2.4 with a plain
`wx.Accessible` standing for the object of 3.4, median in ms:

| Who answers | Idle | A thread using some CPU | A thread using all it can |
|---|---|---|---|
| Windows, as with wx 3.2 | 1.4 | 1.5 | 1.9 |
| The object of wx | 11.7 | 10.7 | 15.6 |
| Subclass written in Python | 1.6 | 2.2 | 241 |
| Subclass in machine code (used) | 1.6 | 1.7 | 1.9 |

## The letter of a radio box

The same subclass technique repairs Alt+letter on a `wx.RadioBox`. When the
letter belongs to a fixed text or a group frame, Windows gives the focus to the
next control that takes Tab. With wxWidgets 3.2 the options came after the frame;
since 3.3 they are inside it, Windows does not look there, and the focus landed on
the field after the box. The frame of each radio box now answers `WM_GETDLGCODE`
with 0 instead of "static", so it gets the focus itself, and an `EVT_SET_FOCUS`
handler gives it to the selected option. Nothing is chosen.
`tests/test_radio_box_keys_gui.py` presses the letters in CI.

## Guarantees

- One page of code for the whole process, written once, then executable and not
  writable. It is never freed: a window may call it at any time. WinZapp keeps
  nothing per control, and comctl32 drops its own record with the window: over
  8000 buttons made and destroyed, private memory grew by 128 KB, less than one
  record each.
- Installed right after `wx.App()`, so for every window of the program. All
  controls of a window are prepared the first time it is shown, those of a
  Settings page when it is built, and any control when it takes the focus, which
  also covers what wx creates by itself (the buttons of a radio box, of a
  standard button row).
- A control with an accessibility class of WinZapp's keeps it. The check is made
  again at each focus, so a class given later wins.
- An owner-drawn check box or radio button is left to wx, which knows its role.
- Where it cannot run (another processor, executable memory refused) the object
  of wx stays: slower, and just as correct. `log.log` then has "wx answers for
  the buttons itself".

## Limits

- A control that got a class of WinZapp's while it already had the focus keeps
  the standard object until the next focus.
- A control added to a window on screen keeps the object of wx until it takes the
  focus, if something reads it before.
- A new button made without a label must get a real name: the tooltip of a button
  is not its name, as it never was with wx 3.2.

## To check with a screen reader

Tab through the main window, a dialog and Settings; a check box and a radio
button before and after being changed; the chat filters (Alt+Shift+F); a button
with a shortcut, which must still be read; "Sending" after a message is sent.
With NVDA, JAWS and Narrator, in light, dark and WhatsApp-style layouts.

## When it can go

When the official wheel lets Python override `CreateAccessible`, or wx makes the
object only for owner-drawn controls. `tests/test_shortcut_annotation.py` fails
if a plain button has an object of its own again.
