import type { Request, Response } from 'express';

// Marks a contact's status as seen: WhatsApp Web's own status player sends the
// READ receipt of the status to its poster, which is what makes the phone stop
// showing the status as unread and lists this account under the poster's
// "Viewed by". WPP (wa-js) wraps exactly that as status.sendReadStatus(chatId,
// statusId), where chatId is the poster's id and statusId the serialized one. A build without it answers
// 'unavailable', never throws: the Python side treats the receipt as best
// effort (core/status_seen.py).
export async function sendStatusSeen(
  { author, statusId }: { author: string; statusId: string }
): Promise<any> {
  const wpp = (globalThis as any).WPP;
  if (typeof statusId !== 'string' || !/^[A-Za-z0-9]{6,80}$/.test(statusId)) {
    return { ok: false, code: 'invalid_request' };
  }
  if (typeof author !== 'string' || !/^[0-9A-Za-z._-]+@(c\.us|s\.whatsapp\.net|lid)$/.test(author)) {
    return { ok: false, code: 'invalid_request' };
  }
  if (typeof wpp?.status?.sendReadStatus !== 'function') {
    return { ok: false, code: 'unavailable' };
  }
  try {
    // wa-js wants the status' serialized id: false_status@broadcast_<id>_<poster>
    await wpp.status.sendReadStatus(author, `false_status@broadcast_${statusId}_${author}`);
  } catch (_) {
    return { ok: false, code: 'unavailable' };
  }
  return { ok: true };
}

export async function statusSeen(req: Request, res: Response) {
  try {
    const page: any = (req.client as any)?.page;
    if (!page || page.isClosed?.()) throw new Error('unavailable');
    const author = String((req.body || {}).author || '');
    const result = await page.evaluate(sendStatusSeen, { author, statusId: req.params.statusId });
    if (result?.ok === true) return res.status(200).json({ status: 'success' });
    const code = typeof result?.code === 'string' ? result.code : 'unavailable';
    return res.status(code === 'invalid_request' ? 400 : 502).json({ status: 'error', code });
  } catch (_) {
    // Never the native error: it can carry status text and ids.
    return res.status(502).json({ status: 'error', code: 'unavailable' });
  }
}
