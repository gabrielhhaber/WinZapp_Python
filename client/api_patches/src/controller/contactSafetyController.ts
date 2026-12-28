import type { Request, Response } from 'express';

// The two actions of WhatsApp Web's contact information drawer that are about
// trust: comparing the security code and reporting the person to WhatsApp.
//
// Both call the page's own functions (WAWebIdentityVerificationApi,
// WAWebReportSpamJob), read over CDP on 2026-12-26. The security code was run
// on a real account; the report was not, because it cannot be taken back.
// Blocking is a separate route the app calls after the report, as WhatsApp Web
// does. The Neonize bridge answers the same bodies (neonize_bridge/
// security_code.py and report_contact.py).
const validPerson = (value: unknown): value is string =>
  typeof value === 'string' && /^\d+@(c\.us|s\.whatsapp\.net|lid)$/.test(value);

// Runs inside the page: self-contained, no closure over anything here.
// `code` is the one WhatsApp shows now (from the @lid), `alternate` the older
// one from the phone number, '' when WhatsApp gives a single code.
export async function securityCodeInPage(request: { contactId: string }): Promise<any> {
  const page = globalThis as any;
  const W = page.WPP?.whatsapp;
  if (!W?.WidFactory) return { error: 'unavailable' };
  const load = (name: string) => { try { return page.require(name); } catch (_) { return null; } };
  let api: any = load('WAWebIdentityVerificationApi');
  if (!api?.getIdentityVerificationData) {
    // It comes with the drawer that shows the code: unknown to the page until
    // that is fetched, which opens nothing (measured 2026-12-26).
    const module = load('Bootloader');
    const bootloader = module?.default || module;
    if (typeof bootloader?.loadModules === 'function') {
      await new Promise<void>((done) => {
        const timer = setTimeout(done, 15000);
        bootloader.loadModules(['WAWebVerificationDrawer.react'], () => { clearTimeout(timer); done(); }, 'WinZapp');
      });
      api = load('WAWebIdentityVerificationApi');
    }
  }
  if (!api?.getIdentityVerificationData) return { error: 'unavailable' };
  const wid = W.WidFactory.createWid(request.contactId.replace('@s.whatsapp.net', '@c.us'));
  const other = (read: any) => { try { return read?.(wid) ?? null; } catch (_) { return null; } };
  const lid = wid.isLid?.() ? wid : other(W.functions?.getCurrentLid);
  const jid = wid.isLid?.() ? other(W.functions?.getPhoneNumber) ?? wid : wid;
  const data = await api.getIdentityVerificationData({ jid, lid, isRemoteGuest: false, shareOwnPn: true });
  const digits = (value: unknown) => (typeof value === 'string' ? value.replace(/\D/g, '') : '');
  const byLid = digits(data?.numericCodeV4);
  const byPhone = digits(data?.numericCodeV3);
  // WhatsApp Web answers nothing until the two people have talked.
  if (!byLid && !byPhone) return { error: 'no_keys' };
  return { code: byLid || byPhone, alternate: byLid ? byPhone : '' };
}

// Runs inside the page: self-contained, no closure over anything here.
export async function reportContactInPage(request: { contactId: string }): Promise<any> {
  const page = globalThis as any;
  const W = page.WPP?.whatsapp;
  if (!W?.WidFactory || !W?.ChatStore) return { error: 'unavailable' };
  const load = (name: string) => { try { return page.require(name); } catch (_) { return null; } };
  const job = load('WAWebReportSpamJob');
  const flow = load('WAWebSpamConstants')?.SpamFlow?.AccountInfoReport;
  if (!job?.reportSpam || !flow) return { error: 'unavailable' };
  const wid = W.WidFactory.createWid(request.contactId.replace('@s.whatsapp.net', '@c.us'));
  let chat = W.ChatStore.get(wid);
  if (!chat) {
    try {
      const other = wid.isLid?.() ? W.functions?.getPhoneNumber?.(wid) : W.functions?.getCurrentLid?.(wid);
      chat = other ? W.ChatStore.get(other) : null;
    } catch (_) {
      chat = null;
    }
  }
  if (!chat) return { error: 'no_chat' };
  const answer = await job.reportSpam(chat, flow);
  return answer?.errorCode ? { error: 'report_failed' } : { reported: true };
}

const STATUS: Record<string, number> = { unavailable: 503, no_keys: 409, no_chat: 404, report_failed: 502 };

async function run(req: Request, res: Response, contactId: unknown, inPage: any, name: string) {
  if (!validPerson(contactId)) {
    return res.status(400).json({ status: 'error', code: 'invalid_contact' });
  }
  try {
    const answer = await (req.client as any)?.page.evaluate(inPage, { contactId });
    if (answer?.error) return res.status(STATUS[answer.error] ?? 500).json({ status: 'error', code: answer.error });
    return res.status(200).json({ status: 'success', response: answer });
  } catch (error) {
    // The error's text can hold the contact's id (docs/traps/log-pii.md).
    req.logger?.error?.(`${name} failed`);
    return res.status(500).json({ status: 'error', code: 'failed' });
  }
}

export async function securityCode(req: Request, res: Response) {
  return run(req, res, req.params.contactId, securityCodeInPage, 'security-code');
}

export async function reportContact(req: Request, res: Response) {
  return run(req, res, req.body?.contactId, reportContactInPage, 'report-contact');
}
