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
  export what somebody protected. With a person, Neonize answers `null` until a
  message brings the setting: that is not a doubt about an answer, and exports.
- **Left out**, as on WhatsApp Web: view once messages, reactions, poll votes,
  protocol records, messages not decrypted or not sent, and the disappearing
  ones (sent since the chat's timer was turned on; all of them when the start of
  a timer that is on is not known). The disappearing ones are counted at the
  end. Records do not say on their own that they were temporary, so messages of
  a timer that was **turned off since** are exported.
- **Media** is only mentioned (WhatsApp Web's export has none either).
- **Format**: WhatsApp's own on Android, `dd/mm/yyyy, hh:mm - Name: text`, always
  day first whatever the system uses: `core/local_history_import/txt_export_reader.py`
  reads it back, and the header line says how the dates are written.
- **Size**: read and written a page at a time, so there is no limit of messages
  (WhatsApp Web stops at 100,000) and memory does not grow with the chat.
- **Stopping**: Cancel, Escape, the vault closing over a locked chat, or WinZapp
  closing. The text goes to `<name>.<random>.part` beside the chosen file and
  replaces it only when complete; a killed process can leave that part file in
  the folder the user chose.
- Never logged: names, addresses, texts or the file's path.

Tests: `tests/test_chat_export.py`.
