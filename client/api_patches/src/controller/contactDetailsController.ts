import type { Request, Response } from 'express';

// What WhatsApp Web's contact information drawer shows of a person or a
// business and no other route answers: the username, the blue verified badge,
// who manages the chat, the advanced chat privacy and the business profile
// (category, description, address, e-mail, sites, opening hours, since when).
//
// Read from the drawer's program text and run over CDP on a real account
// (2026-12-26, WAWebContactInfoDrawer.react and its sections). It only reads.
// The same person can be two contacts, by number and by @lid, and a field may
// be filled in only one of them, so every field is taken from the first form
// that has it. The Neonize bridge answers the same body
// (neonize_bridge/contact_details.py).
//
// A group is answered too, with its advanced chat privacy: the only field of
// these a group has.
const validContact = (value: unknown): value is string =>
  typeof value === 'string' && /^(\d+@(c\.us|s\.whatsapp\.net|lid)|\d+(-\d+)?@g\.us)$/.test(value);

// Runs inside the page: self-contained, no closure over anything here.
export async function contactDetailsInPage(request: { contactId: string; timeout: number }): Promise<any> {
  const page = globalThis as any;
  const W = page.WPP?.whatsapp;
  if (!W?.WidFactory || !W?.ContactStore) return { error: 'unavailable' };
  const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '');
  const module = (name: string) => {
    try { return page.require(name); } catch (_) { return null; }
  };
  const wid = W.WidFactory.createWid(request.contactId.replace('@s.whatsapp.net', '@c.us'));
  const forms = [wid];
  try {
    const other = wid.isLid?.() ? W.functions?.getPhoneNumber?.(wid) : W.functions?.getCurrentLid?.(wid);
    if (other) forms.push(other);
  } catch (_) {
    // Only one form known.
  }
  const contacts = forms.map((id: any) => W.ContactStore.get(id)).filter(Boolean);
  const chats = forms.map((id: any) => W.ChatStore?.get?.(id)).filter(Boolean);

  // Who reads the messages on the business's side, by WhatsApp Web's own rule
  // (WAWebContactInfoEncryptionSection).
  const managedBy = () => {
    if (contacts.some((c: any) => c.isHosted === true)) return 'meta';
    const rules = module('WAWebPrivacyModeSystemMsg');
    for (const contact of contacts) {
      if (!contact.privacyMode || !rules?.getReducedPrivacyMode) continue;
      const mode = rules.getReducedPrivacyMode(contact.privacyMode);
      if (mode === rules.ReducedPrivacyMode.FB) return 'meta';
      if (mode === rules.ReducedPrivacyMode.BSP) return 'partner';
    }
    return null;
  };

  const businessOf = async () => {
    const contact = contacts.find((c: any) => c.isBusiness === true || c.isEnterprise === true);
    if (!contact || !W.BusinessProfileStore?.fetchBizProfile) return null;
    let timer: any;
    const late = new Promise((resolve) => { timer = setTimeout(() => resolve(null), request.timeout); });
    let profile: any = null;
    try {
      profile = await Promise.race([W.BusinessProfileStore.fetchBizProfile(contact.id), late]);
    } catch (_) {
      profile = null;
    } finally {
      clearTimeout(timer);
    }
    if (!profile) return null;
    const hours: any[] = [];
    for (const [day, entry] of Object.entries(profile.businessHours?.config ?? {}) as any) {
      hours.push({ day, mode: text(entry?.mode),
                   ranges: (entry?.hours ?? []).filter((r: any) => Array.isArray(r) && r.length === 2) });
    }
    return {
      categories: (profile.categories ?? []).map((c: any) => text(c?.localized_display_name)).filter(Boolean),
      description: text(profile.description),
      address: text(profile.address),
      email: text(profile.email),
      websites: (profile.website ?? []).map((site: any) => text(site?.url)).filter(Boolean),
      hours,
      memberSince: text(profile.memberSinceText),
    };
  };

  return {
    username: contacts.map((c: any) => text(c.username)).find(Boolean) ?? '',
    verified: contacts.some((c: any) => c.verifiedLevel === 2),
    managedBy: managedBy(),
    advancedPrivacy: chats.length
      ? chats.some((c: any) => c.limitSharing?.sharingLimited === true || c.acp2Setting?.enabled === true)
      : null,
    business: await businessOf(),
  };
}

export async function contactDetails(req: Request, res: Response) {
  const contactId = req.params.contactId;
  if (!validContact(contactId)) {
    return res.status(400).json({ status: 'error', code: 'invalid_contact' });
  }
  try {
    const page = (req.client as any)?.page;
    const answer = await page.evaluate(contactDetailsInPage, { contactId, timeout: 4000 });
    if (answer?.error) return res.status(503).json({ status: 'error', code: answer.error });
    return res.status(200).json({ status: 'success', response: answer });
  } catch (error) {
    // The error's text can hold the contact's id (docs/traps/log-pii.md).
    req.logger?.error?.('contact-details failed');
    return res.status(500).json({ status: 'error', code: 'contact_details_failed' });
  }
}
