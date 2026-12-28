# The Alt+letter of a group of options

`client/ui/radio_box_letters.py`. Windows only.

## The problem

The `&` in the caption of a `wx.RadioBox` did nothing, on wxWidgets 3.2.8 and on
3.4.0, and no screen reader said it. Two causes:

- **The key.** `IsDialogMessage()` looks for the letter among the controls of a
  window. One marked `WS_EX_CONTROLPARENT` is searched inside and never read
  itself, and `wxStaticBox::MSWGetStyle()` marks every group box, the frame of a
  `wx.RadioBox` included. Without the mark Tab would not enter the options.
- **The speech.** NVDA leaves out the shortcut of a group the focus enters
  (`_objectSpeech_calculateAllowedProps`: `keyboardShortcut` is False for
  `FOCUSENTERED`, lists excepted). It covered the Alt+Shift+F of the chat filter
  too.

## Where the letter arrives

Measured with real keys in a visible dialog, wxPython 4.4.0, 2026-12-28. When no
control has the letter, Windows does **not** give the character to the focused
control: it handles it for the window, which receives
`WM_SYSCOMMAND` / `SC_KEYMENU` with the character in `lParam`, to look for a menu.

| Focus in | Who receives `SC_KEYMENU` |
|---|---|
| Text field, list, check box, option, number field, in a dialog | The dialog |
| Multi-line text field | The field itself (it also gets the character) |

The first version waited for `EVT_CHAR` at the application. Only a multi-line
field produces it, and the test that agreed had made the event by hand.

## What is done

- A window subclass passes that one question to `go_to_letter()`, which focuses
  the box with that letter in the window that has the keyboard: visible, enabled,
  the next one if several share it. The focus lands on the chosen option and the
  choice does not change. The subclass is put on the focused control and every
  window around it each time a control takes the focus: which one is asked
  depends on the control and on the kind of window.
- The filter is machine code, for the reason given in
  [native-accessible-objects.md](native-accessible-objects.md): it sees every
  message of the window, and Python runs only for this one.
- The group is annotated with the letter as its shortcut and as its description
  (`set_spoken_shortcut` in `ui/shortcut_annotation.py`). NVDA reads the
  description right after the name: "Background notification content grouping
  Alt+B". Done when the window is shown, when a Settings page is built, and again
  on focus, which covers a caption that changed. A box with the shortcut of a
  command (`annotate_shortcut`) keeps that one.

## Guarantees

- Accelerators and the letters of other controls win, because Windows asks only
  after them. The letters of the window's menu bar win too (`_opens_a_menu`).
  `EVT_CHAR_HOOK` is not used: it runs before all three.
- The letter is the character typed, so it follows the keyboard layout.
- Every `wx.RadioBox` is covered, present and future: nothing to do per dialog.

## Limits

- A letter shared with a button, check box, field or menu never reaches the box.
  The mnemonic tests keep letters unique on a screen, and
  `tests/test_radio_box_letters.py` keeps those of the main window apart from its
  menus. A new group in the main window goes into its `MAIN_WINDOW_CAPTIONS`.
- With "Report object descriptions" off, NVDA does not read it.
- NVDA prefers, as description of a group, a text that directly follows it and
  is not the label of a field.
- The bare letter, without Alt, that Windows accepts on a check box or button,
  does not lead to a box.
- Where the machine code cannot run (anything but 64-bit x86) the letter does
  nothing, as before; `log.log` then has "the letters of groups do not work".

## To check with a screen reader

Settings, Notifications: the letter of each group from the search field, the
category list, a check box, a number field and another group, and what is read on
arriving. The chat filter with Alt+Shift+F, in both chat lists. The menus of the
main window with Alt and their letter.
