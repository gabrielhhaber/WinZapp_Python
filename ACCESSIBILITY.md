# Accessibility

WinZapp is built mainly for blind and low-vision users. This page says what we aim for, what is supported, what we know does not work well yet, and how to report a barrier.

## What we aim for

- Every function can be used with the keyboard alone. The interface uses standard wxPython controls (lists, text boxes, menus, dialogs), not custom-drawn ones, so screen readers read them reliably.
- Screen readers are reached through accessible-output2. WinZapp also speaks its own announcements (new messages, typing, call events and so on), which can be changed in Settings > Accessibility.
- Sounds mark events (sending, receiving, recording, calls), so you do not depend on speech alone.
- The shortcut list is in the program (F1) and in the user guide. Many shortcuts can be changed.

## Screen readers and systems

- Windows 10 and Windows 11, 64-bit.
- WinZapp works with screen readers on Windows. It has been tested with NVDA by most users.
- We do not yet know how well it works with other screen readers. Reports from people who use them are welcome.
- A screen reader is optional.

## Known limitations

- With the Neonize engine, some users report that the screen reader announces controls slowly when moving through a chat with the keyboard (#992). Messages themselves are read normally.
- Very large history sizes once froze the interface for a while when a chat was refreshed (#812). This is fixed: the setting "When opening a chat, show up to this many messages" (Settings > Messages) is now capped at 1,000. If you still see freezes, please report them.
- Features with no equivalent in WhatsApp Web, or that depend on the engine, may be missing or work differently.
- Alpha versions can have accessibility regressions. If something that worked stops working after an update, please report it with the version number.

## How to report an accessibility barrier

Open an issue on GitHub: https://github.com/gabrielhhaber/WinZapp_Python/issues

Please include:

- the WinZapp version (Help > About the program) and the engine (WPPConnect or Neonize);
- your Windows version, your screen reader and its version;
- what you did, what the screen reader said, and what you expected it to say;
- for slowness or freezes, the approximate time it happened and the log from Settings > Advanced > "Export this account's logs...", exported before restarting WinZapp. Remove phone numbers, names and messages from the log before attaching it.

You do not need to know how to code. A plain description of what happened is enough.
