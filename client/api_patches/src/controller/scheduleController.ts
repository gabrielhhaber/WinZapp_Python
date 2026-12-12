import type { Request, Response } from 'express';
import { readScheduledMessages, scheduleMessage, unscheduleMessage } from '../util/scheduledRuntime';

// Scheduled messages (util/scheduledRuntime.ts): WhatsApp Web's own "schedule
// message". The client reads them in client/core/scheduled_messages.py. The
// Neonize bridge does not answer these routes. Errors are static codes: a
// native error can carry phone numbers and the message's text.

const MESSAGE_ID = /^(true|false)_[\w.:-]+@[\w.]+_[\w]+(_[\w.:@-]+)?$/;
const CHAT_ID = /^[\w.:-]+@(c\.us|s\.whatsapp\.net|lid|g\.us)$/;
const MAX_TEXT = 65536;
// A photo or video travels as base64 in the JSON body (50 MB cap in index.ts).
const MEDIA_TYPES = ['image', 'video'];
const MAX_BASE64 = 45 * 1024 * 1024;
const BASE64 = /^[A-Za-z0-9+/]+={0,2}$/;
const MIMETYPE = /^(image|video)\/[\w.+-]{1,40}$/;

function pageOf(req: Request) {
  const page = (req.client as any)?.page;
  return page && !page.isClosed() ? page : undefined;
}

function fail(res: Response, outcome: any, fallback: string) {
  const code = outcome?.error || fallback;
  const status = /invalid|out_of_window|limit|not_found|unavailable/.test(code) ? 400 : 503;
  const body: any = { status: 'error', code };
  if (code === 'schedule_out_of_window') { body.min = outcome.min; body.max = outcome.max; }
  return res.status(status).json(body);
}

/** The fields of a schedule-message body, or null when one is malformed. */
export function scheduleFields(body: any) {
  const chatId = String(body?.phone || body?.chatId || '');
  const text = body?.message ?? body?.text;
  const scheduledTime = body?.scheduledTime;
  const hasMedia = body?.base64 !== undefined && body?.base64 !== null && body?.base64 !== '';
  if (!CHAT_ID.test(chatId) || typeof text !== 'string' || (!hasMedia && !text.trim())
      || text.length > MAX_TEXT || !Number.isSafeInteger(scheduledTime) || scheduledTime <= 0) {
    return null;
  }
  if (!hasMedia) return { chatId, text, scheduledTime };
  const data = body.base64;
  const type = String(body?.type || '');
  const mimetype = String(body?.mimetype || '') || (type === 'image' ? 'image/jpeg' : 'video/mp4');
  if (typeof data !== 'string' || data.length > MAX_BASE64 || !BASE64.test(data)
      || !MEDIA_TYPES.includes(type) || !MIMETYPE.test(mimetype)
      || !mimetype.startsWith(type + '/')) {
    return null;
  }
  const filename = String(body?.filename || type).replace(/[\\/:*?"<>|\r\n]/g, '_').slice(0, 120);
  return { chatId, text, scheduledTime, media: { type, base64: data, mimetype, filename } };
}

export async function scheduleMessageRoute(req: Request, res: Response) {
  const fields = scheduleFields(req.body || {});
  if (!fields) return res.status(400).json({ status: 'error', code: 'schedule_invalid' });
  const page = pageOf(req);
  if (!page) return res.status(503).json({ status: 'error', code: 'schedule_unavailable' });
  try {
    const outcome = await page.evaluate(scheduleMessage, fields);
    if (!outcome?.ok) return fail(res, outcome, 'schedule_failed');
    return res.status(200).json({ status: 'success', response: { id: outcome.id || '' } });
  } catch (_) {
    return res.status(503).json({ status: 'error', code: 'schedule_failed' });
  }
}

export async function listScheduledRoute(req: Request, res: Response) {
  const chatId = String(req.body?.phone || req.body?.chatId || '');
  if (!CHAT_ID.test(chatId)) return res.status(400).json({ status: 'error', code: 'schedule_invalid' });
  const page = pageOf(req);
  if (!page) return res.status(503).json({ status: 'error', code: 'schedule_unavailable' });
  try {
    const outcome = await page.evaluate(readScheduledMessages, { chatId });
    if (!outcome?.ok) return fail(res, outcome, 'schedule_unavailable');
    return res.status(200).json({ status: 'success', response: outcome.items });
  } catch (_) {
    return res.status(503).json({ status: 'error', code: 'schedule_unavailable' });
  }
}

export async function unscheduleRoute(req: Request, res: Response) {
  const chatId = String(req.body?.phone || req.body?.chatId || '');
  const messageId = String(req.body?.messageId || '');
  if (!CHAT_ID.test(chatId) || !MESSAGE_ID.test(messageId)) {
    return res.status(400).json({ status: 'error', code: 'schedule_invalid' });
  }
  const page = pageOf(req);
  if (!page) return res.status(503).json({ status: 'error', code: 'schedule_unavailable' });
  try {
    const outcome = await page.evaluate(unscheduleMessage, { chatId, messageId });
    if (!outcome?.ok) return fail(res, outcome, 'unschedule_failed');
    return res.status(200).json({ status: 'success' });
  } catch (_) {
    return res.status(503).json({ status: 'error', code: 'unschedule_failed' });
  }
}
