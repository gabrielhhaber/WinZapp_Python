# Contact information (the personal chat's data window)

The window (`client/ui/dialogs/conversation_data_dialog.py`) shows in its
Overview what WhatsApp Web's contact information drawer shows. Name, number,
profile name and business flag come from `/contact/`; the rest was added for
issue #258 (2026-12-26) through one route both engines answer with one shape:

```
GET /api/:session/contact-details/:contactId
{username, verified, managedBy: "meta"|"partner"|null, advancedPrivacy: bool|null,
 business: null | {categories[], description, address, email, websites[],
                   hours: [{day, mode, ranges: [[open, close]]}], memberSince}}
```

| part | WPPConnect (`contactDetailsController.ts`) | Neonize (`contact_details.py`) |
| --- | --- | --- |
| username, blue badge | contact model, whichever of its number and @lid forms has the field | usync `<username/>`, `<verified_name verified_level>` |
| who manages the chat | `isHosted`, `WAWebPrivacyModeSystemMsg` | `is_hosted` device, `actual_actors`/`host_storage` |
| advanced chat privacy | `chat.limitSharing`, `chat.acp2Setting` | kept from the messages and the history (`advanced_privacy.py`); `null` until something told it |
| business profile | `BusinessProfileStore.fetchBizProfile` | the `w:biz` business_profile IQ (`biz_iq.py`) |

A group is answered too, with `advancedPrivacy` alone (the other fields empty):
the group's Overview says it. WPPConnect reads the chat model; Neonize asks the
group's data again with whatsmeow's own query, because its `GroupInfo` leaves
out the `<limit_sharing_enabled/>` and `<limit_companion_sharing_enabled/>`
nodes that say it.

A person's setting never comes from the server. On Neonize it is read from the
history sync (`Conversation.limitSharing`), the notice of a change and the
`messageContextInfo` every message of such a chat carries, in the older form
and the newer one (`ACP2Setting`); the newest timestamp wins
(`chats.privacy`, `chats.privacy_ts` in `bridge.db`). A chat paired before
this and quiet since stays unknown, so no line, until a message says it. The
answer about a person carries `advancedPrivacySource: "messages"` there, so that
the chat export can tell this `null` from a question without an answer.

Rules:

- The lines are built in `client/core/contact_details.py`. A field that is
  missing or odd gives no line; nothing is ever told as "no" or "off".
- The request (`client/main_window/contact_details.py`) ends **before** the
  text is filled in: the text takes the focus and is read out once, so a line
  added later would not be heard. It waits 6 s at most and its failure only
  leaves the lines out.
- A chat a business has handled by Meta or by another company is not told as
  "only people in this chat can read": WhatsApp's own sentence takes the place
  of the encryption one (`chat_notices.encryption_lines`).
- A day the business left out of its hours is closed, as WhatsApp shows it.
  Hours are the business's own local time.
- `memberSince` is WhatsApp's English text ("Joined in March, 2019"), read for
  its month and year; any other wording gives no line.

Checked over CDP on a real account: the WPPConnect function, on businesses,
people with a username and Meta-hosted businesses. Not run on a real account:
the Neonize queries. Not offered: the linked Facebook/Instagram pages, which
WhatsApp Web had switched off.

## Security code and report

Two buttons of a person's Overview (`client/ui/dialogs/contact_safety.py`;
rules in `client/core/contact_safety.py`; requests in
`client/main_window/contact_safety.py`), not shown for the user's own chat or
WhatsApp's bots.

```
GET  /api/:session/security-code/:contactId  {code, alternate}   60 digits each
POST /api/:session/report-contact {contactId}
```

**Security code.** `code` is computed from the two @lids (what WhatsApp shows
now), `alternate` from the phone numbers, empty when WhatsApp gives one code.
409 `no_keys` means a device has no key yet: exchange a message first. Any other
failure is told as a failure, without that advice.

- WPPConnect asks the page (`WAWebIdentityVerificationApi`), which first fetches
  the drawer that brings the module, when nothing else has.
- Neonize computes it (`security_code.py`): for each person, 5200 rounds of
  SHA-512 over the sorted identity keys of all their devices and the
  identifier. The keys come from the engine's own store through
  `SecurityCodeKeys` (whatsmeow 0021, neonize 0042), never from the server
  alone, or a replaced key would not be noticed. A DLL without it answers 503.
- This computer's own key is added by `SecurityCodeKeys` itself and left out of
  the device list (whatsmeow 0022): `GetUserDevices` does list the local device,
  whatever its comment says, and counted twice the code matches nobody's.
- The computation gave the same 60 digits as WhatsApp Web for a real contact
  with three devices on each side. The bridge's route itself was not run on a
  real account.
- There is no QR code: the digits are what a blind person can compare.

**Report.** The last five received messages go to WhatsApp, as in WhatsApp
Web; the block, when asked for, only follows an accepted report. It is sent
once, and has three outcomes: taken, refused, and not confirmed (a timeout, a
lost answer: 500 or 504), which is told as such because it may have been taken
all the same. When the block was asked for and did not follow, that is said too.
WPPConnect calls
`WAWebReportSpamJob.reportSpam`; Neonize builds the `spam` IQ
(`report_contact.py`). **Never tried against WhatsApp on either engine**: it
cannot be taken back, so the stanza is only checked against WhatsApp Web's code.
