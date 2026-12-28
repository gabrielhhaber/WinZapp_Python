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
  `FOCUSENTERED`, lists excepted), and Windows reports none for an option.
  The same silence covered the Alt+Shift+F of the chat filter, which was
  annotated on the frame.

## What is done

- A letter that Windows finds no control for reaches the focused window as a
  character, and wx asks the application last. `_on_char`, bound to the
  `wx.App`, then goes to the box with that letter in the same window: visible,
  enabled, the next one if several share it. The focus lands on the chosen
  option and the choice does not change.
- The options are annotated with the letter (`set_spoken_shortcut` in
  `ui/shortcut_annotation.py`) when the window is shown, when a Settings page is
  built, and again on focus, which covers a caption that changed.
- The text field of a `wx.SpinCtrl` gets a window subclass, on its first focus,
  that sends `WM_SYSCHAR` to the control: `wxBuddyTextWndProc` forwards the
  other keys but not that one. Machine code, for the reason given in
  [native-accessible-objects.md](native-accessible-objects.md).

## Guarantees

- Accelerators and the letters of other controls win: nothing is taken from
  Windows. `EVT_CHAR_HOOK` is not used because it runs before both, and a key it
  swallows with Alt can leave Windows opening the menu when Alt is released.
- The letter is the character typed, so it follows the keyboard layout.
- Every `wx.RadioBox` is covered, present and future: nothing to do per dialog.

## Limits

- The letter is read on each option, not only on entering the group.
- A letter shared with a button, check box or field never reaches the box. The
  mnemonic tests keep letters unique on a screen.
- The bare letter, without Alt, that Windows accepts on a check box or button,
  does not lead to a box.
- Where the machine code cannot run (anything but 64-bit x86) the letter does
  not work from a number field.

## To check with a screen reader

Settings, Notifications: the letter of each group from the search field, the
category list, a check box, a number field and another group; what is read on
arriving and with the arrows. The chat filter with Alt+Shift+F.
