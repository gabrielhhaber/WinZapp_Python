# Messages I send through a broadcast list (Neonize)

Code: `neonize_bridge/own_broadcasts.py`. Contacts' lists are the other case,
`neonize_bridge/broadcast_lists.py`.

The phone shows such a message in each recipient's 1:1 chat. A linked device
gets it once, with `<id>@broadcast` as the chat. The bridge files one copy per
recipient (same message id, one `msgs` row per chat), from:

1. `MessageSource.BroadcastRecipients`, when the message carries it;
2. otherwise the delivery/read receipts, each naming its recipient. Until the
   first one, the message waits under the list with no chat row;
3. in a history block, `WebMessageInfo.userReceipt`.

Whether WhatsApp sends (1) and (3) to a linked device was not verified on a
real account when this was written; the log line `broadcast list message of
mine: N recipient(s) named` answers it for (1).

Rules for a copy (`broadcastRecipient` marks it):

- its ticks and reactions are only its contact's;
- star, delete for me and phone-side changes stay in their chat
  (`Store.copy_chat`);
- edit and delete for everyone from WinZapp are refused: what a command sent to
  the contact's chat does to a list message was not tested.

The client lists no `@broadcast` conversation (`core/listed_chats.py`), so a
list message with no recipient known anywhere is not shown.
