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
| advanced chat privacy | `chat.limitSharing` | not known: `null`, no line |
| business profile | `BusinessProfileStore.fetchBizProfile` | the `w:biz` business_profile IQ (`biz_iq.py`) |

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
the Neonize queries. Not offered: reporting a contact and comparing the
security code, which are actions of that drawer and not information, and the
linked Facebook/Instagram pages, which WhatsApp Web had switched off.
