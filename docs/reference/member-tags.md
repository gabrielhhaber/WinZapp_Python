# Member tags of a group

The short text each member writes about themselves in a group, shown beside
their name ("member tag" on WhatsApp). WinZapp tells it in the row of each
participant, in the group's data window, and changes the user's own there
(button "My tag in this group…", also in the context menu of the user's own
row). Nobody can change somebody else's, on WhatsApp either.

```
GET  /api/:session/member-tags/:groupId        -> {mine, tags: [{id, phone, tag}]}
POST /api/:session/member-tags/:groupId/mine   {tag}  ("" removes it) -> {done: true}
```

| part | WPPConnect (`memberTagsController.ts`) | Neonize (`neonize_bridge/member_tags.py`) |
| --- | --- | --- |
| who has a tag | WhatsApp Web's own collection | kept in `member_tags` of `bridge.db`: the history sync and the changes received |
| which text is valid | WhatsApp Web's function | `valid_tag()`, compared with it over all of Unicode: 20 code points newer than one of the two tables differ |
| change | WhatsApp Web's sender | `protocolMessage` 30 (`GROUP_MEMBER_LABEL_CHANGE`) with the `<meta appdata="member_tag">` node, by `send_raw_message` |

- **There is no query that lists the tags.** On Neonize, an account paired
  before this existed knows only the tags changed since. A new pairing takes
  those the history sync carries for each group; that was not tried on a real
  account, and a group that comes only as metadata brings none.
- One's own change is never stamped before the one it replaces
  (`change_time()`): with this computer's clock behind the phone's, every device
  would take it for an older one.
- The newest timestamp wins and a removed tag is kept as an empty one, so a late
  notice does not bring it back.
- Refusals carry a `code`: `invalid_tag` (400), `not_in_group` (403),
  `group_unavailable` (404), `refused` (409), `unavailable` (503),
  `unconfirmed` (504). The client repeats the reason
  (`client/core/member_tags.py`) and never decides which text is valid itself.
- `unconfirmed` is not a failure: the change left and may have been done. It is
  told as such, never sent again, and the tags are read again.
- The request for the tags runs with the others that fill the window, before
  the rows are written, with a short limit: a row rewritten later would be read
  again by the screen reader. No answer leaves the tags and the button out.
- The tag is not told beside the sender in the messages list, where WhatsApp
  shows it: it would be read at every message.
- Never logged: the group, the person or the text.

Tests: `tests/test_member_tags.py`, `neonize_bridge/test_member_tags.py`,
`client/api_patches/src/tests/controller/memberTagsController.test.ts`.
