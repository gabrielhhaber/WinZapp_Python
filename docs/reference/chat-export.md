# Exporting a chat

"Export chat…" in the context menu of a conversation or group saves its messages
as a text file, as WhatsApp's option of the same name. The whole chat or a
period (two days, both included).

| part | where |
| --- | --- |
| what may be exported, the lines, the file | `client/core/chat_export.py` (no window) |
| one page of the database, by time | `client/core/chat_export_store.py` |
| names and texts of the lines, menu item | `client/ui/conversation_panel/chat_export.py` |
| the window | `client/ui/dialogs/chat_export_dialog.py` |

- **Source**: the local database, so both engines behave the same. What was
  never synced to this computer is not in the file, and its first line says so.
- **Advanced chat privacy** forbids exporting. It is asked of the engine at each
  export (`contact-details`); no answer refuses too, because a doubt must not
  export what somebody protected. `null` is such a doubt (on WhatsApp Web, no
  chat loaded under that address), except for a person on Neonize, which knows
  the setting only from the messages that carry it and says so with
  `advancedPrivacySource: "messages"`: there `null` is "none ever did".
- **What goes in** is what the messages list shows
  (`_is_displayable_message()`), with the same words; a message deleted for
  everyone is the line that says so. **Left out** of that, as on WhatsApp Web:
  view once messages, reactions, poll votes, messages not decrypted or not sent,
  and the disappearing
  ones (sent since the chat's timer was turned on; all of them when the start of
  a timer that is on is not known; a notice of the group is not one). The disappearing ones are counted at the
  end. Records do not say on their own that they were temporary, so messages of
  a timer that was **turned off since** are exported.
- **Names** are the ones the list knows. Nobody is asked about, or a long
  history would start a request for each stranger in it; who has no name is
  "Unnamed contact", never the digits of an `@lid`. A row of a text history
  imported into a group has no participant, only the name it came with.
- **Media** is only mentioned (WhatsApp Web's export has none either).
- **Format**: WhatsApp's own on Android, `dd/mm/yyyy, hh:mm - Name: text`, always
  day first whatever the system uses: `core/local_history_import/txt_export_reader.py`
  reads it back (media as the text that mentions them), and the header line says
  how the dates are written.
- **Size**: read and written a page at a time, so there is no limit of messages
  (WhatsApp Web stops at 100,000) and memory does not grow with the chat. The spoken progress follows the clock, not the count.
- **A message stored under two addresses** (`@lid` and number) is written once,
  the copy the conversation keeps: the newest, but one that says the message was
  deleted before its text, and a decrypted one before its placeholder. The page
  query marks the others by the columns in clear.
- **Erased meanwhile** (a logout from the phone, F5, "clear chat"): each page
  starts with the last record of the one before; when it is gone the export
  fails instead of taking the empty page for the end of the chat. The first
  record of every address is looked for again once all of them were read.
- **Stopping**: Cancel, Escape, the vault closing over a locked chat, or WinZapp
  closing. The text goes to `<name>.<random>.part` beside the chosen file and
  replaces it only when complete; a killed process can leave that part file in
  the folder the user chose.
- Never logged: names, addresses, texts or the file's path.

Tests: `tests/test_chat_export.py`.
