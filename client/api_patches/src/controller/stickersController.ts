import axios from 'axios';
import type { Request, Response } from 'express';

import { askPhoneForMedia } from '../util/mediaReupload';
import { missingReplyQuoteResponse } from '../util/quotedMessagePreflight';
import { stickersRuntime } from '../util/stickersRuntime';

// WinZapp's sticker routes: favourites, recent stickers, and sending a sticker
// that is already on WhatsApp's servers (a favourite, a recent one, one from
// the sticker store or one received in a chat), sound included. The Neonize
// bridge answers the same routes (neonize_bridge/stickers.py).

const CHAT = /^\d+(-\d+)?@(c\.us|s\.whatsapp\.net|lid|g\.us|newsletter)$/;
const MESSAGE = /^(true|false)_[\w.@-]+_[A-Za-z0-9]+(_[\w.@:-]+)?$/;
const HASH = /^[A-Za-z0-9+/_=-]{16,128}$/;
const PATH = /^\/[\x21-\x7e]{1,2048}$/;
const URL_TEXT = /^https:\/\/[\x21-\x7e]{1,2048}$/;
const KNOWN_ERRORS = new Set([
  'stickers_unavailable', 'sticker_message_not_found', 'sticker_chat_not_found',
  'sticker_invalid', 'sticker_not_sendable', 'sticker_send_failed',
  'sticker_unconfirmed', 'quoted_message_not_found',
]);

/** Why an expired file cannot be had at all; any other reason may pass. */
const FOR_GOOD = new Set(['gone', 'not_found', 'no_message', 'sound_gone']);
/** The client waits 90 s (SEND_TIMEOUT); the connection check before the route
 * can take 8 s and the second try 30 s to download the file: later than this,
 * the sticker could leave after the client gave up on it. */
const LAST_START_MS = 48000;

function text(value: unknown, max = 512): string {
  return typeof value === 'string' ? value.slice(0, max) : '';
}

// The descriptor fields the page may use, each checked: nothing else reaches
// WhatsApp Web's modules.
export function cleanDescriptor(raw: any): Record<string, unknown> | null {
  if (!raw || typeof raw !== 'object') return null;
  const filehash = text(raw.filehash || raw.id, 128);
  const mediaKey = text(raw.mediaKey, 128);
  const directPath = text(raw.directPath, 2048);
  const url = text(raw.deprecatedMms3Url, 2048);
  if (!HASH.test(filehash) || !HASH.test(mediaKey)) return null;
  if (!(PATH.test(directPath) || URL_TEXT.test(url))) return null;
  const out: Record<string, unknown> = {
    id: filehash, filehash, mediaKey,
    directPath: PATH.test(directPath) ? directPath : '',
    deprecatedMms3Url: URL_TEXT.test(url) ? url : '',
    encFilehash: HASH.test(text(raw.encFilehash, 128)) ? raw.encFilehash : '',
    mimetype: raw.mimetype === 'application/was' ? 'application/was' : 'image/webp',
  };
  for (const name of ['width', 'height', 'size', 'mediaKeyTimestamp']) {
    const n = Number(raw[name]);
    if (Number.isFinite(n) && n > 0) out[name] = Math.floor(n);
  }
  for (const name of ['isAnimated', 'isLottie', 'isAvatar', 'isAiSticker']) {
    if (raw[name] === true) out[name] = true;
  }
  if (Array.isArray(raw.emojis)) {
    out.emojis = raw.emojis.filter((e: unknown) => typeof e === 'string').slice(0, 12)
      .map((e: string) => e.slice(0, 16));
  }
  for (const name of ['accessibilityLabel', 'packId', 'packName', 'packPublisher']) {
    if (text(raw[name])) out[name] = text(raw[name]);
  }
  const audio = raw.stickerAudio;
  if (audio && typeof audio === 'object' && HASH.test(text(audio.mediaKey, 128))
      && (PATH.test(text(audio.directPath, 2048)) || URL_TEXT.test(text(audio.deprecatedMms3Url, 2048)))) {
    const sound: Record<string, unknown> = {
      mediaKey: audio.mediaKey,
      directPath: PATH.test(text(audio.directPath, 2048)) ? audio.directPath : '',
      deprecatedMms3Url: URL_TEXT.test(text(audio.deprecatedMms3Url, 2048)) ? audio.deprecatedMms3Url : '',
      mimetype: /^audio\/[\w.+-]+(; ?codecs=[\w.-]+)?$/.test(text(audio.mimetype, 64))
        ? audio.mimetype : 'audio/ogg; codecs=opus',
    };
    for (const name of ['filehash', 'encFilehash']) {
      if (HASH.test(text(audio[name], 128))) sound[name] = audio[name];
    }
    for (const name of ['size', 'duration', 'mediaKeyTimestamp']) {
      const n = Number(audio[name]);
      if (Number.isFinite(n) && n > 0) sound[name] = Math.floor(n);
    }
    out.stickerAudio = sound;
  }
  return out;
}

function page(req: Request) {
  const value = (req.client as any)?.page;
  return value && !value.isClosed() ? value : null;
}

/** Is a sticker's sound still on the server: 'there', 'sound_gone', or
 * 'sound_unknown' when the server did not say. */
async function soundState(address: string): Promise<string> {
  try {
    // always WhatsApp's own host: the address was written by who sent it
    const { pathname, search } = new URL(address, 'https://mmg.whatsapp.net');
    const answer = await axios.get(`https://mmg.whatsapp.net${pathname}${search}`, {
      responseType: 'stream', timeout: 10000, signal: AbortSignal.timeout(10000),
      validateStatus: () => true, headers: { origin: 'https://web.whatsapp.com/' } });
    answer.data?.destroy?.();
    if (answer.status === 200) return 'there';
    return [403, 404, 410].includes(answer.status) ? 'sound_gone' : 'sound_unknown';
  } catch (_) {
    return 'sound_unknown';
  }
}

/** {soundPath}: which of a sticker's sounds to send, "" when it has none or
 * `mayBeMute` (the sticker asked for never had one); `unsure` when the server
 * did not say of any. {reason} when every one is gone. */
async function liveSound(paths: string[], mayBeMute = false): Promise<any> {
  const states = await Promise.all(paths.map(soundState));
  const there = paths[states.indexOf('there')];
  if (there) return { soundPath: there };
  const unsure = paths[states.indexOf('sound_unknown')];
  if (unsure) return { soundPath: unsure, unsure: true };
  return paths.length && !mayBeMute ? { reason: 'sound_gone' } : { soundPath: '' };
}

/** {directPath, soundPath} of a received sticker's file, uploaded again by the
 * phone, or {reason}. The phone answers for the picture only: unless its sound
 * is there the sticker would go out mute, so it is not even asked. */
async function freshLink(req: Request, request: Record<string, unknown>, soundPaths: string[], started: number) {
  if (!request.messageId) return { reason: 'no_message' };
  const sound = await liveSound(soundPaths);
  if (sound.reason || sound.unsure) return { reason: sound.reason || 'sound_unknown' };
  const asked: any = await askPhoneForMedia(req.client, String(request.messageId),
    { type: 'sticker' }, Date.now() - started).catch(() => ({ reason: 'failed' }));
  if (asked.directPath && Date.now() - started > LAST_START_MS) return { reason: 'too_late' };
  return { ...asked, soundPath: sound.soundPath };
}

/**
 * One action in the page. A send stops there, before anything leaves, to have
 * its sound looked at ({soundPaths}) and when its file left the server
 * ({fileGone}): it is then asked for again, a received sticker's file with the
 * link the phone answers. So no sticker goes twice.
 */
async function inPage(req: Request, target: any, request: Record<string, unknown>) {
  const started = Date.now();
  let answer = await target.evaluate(stickersRuntime, request);
  if (answer?.soundPaths && !answer.fileGone) {
    // unsure (a proxy only the browser goes through, say) is no reason to
    // refuse what has always been sent
    const { reason, soundPath } = await liveSound(answer.soundPaths, answer.mayBeMute);
    if (reason) throw new Error('sticker_not_sendable');
    answer = await target.evaluate(stickersRuntime, { ...request, soundPath });
  }
  if (answer?.fileGone) {
    const asked: any = await freshLink(req, request, answer.soundPaths || [], started);
    (req as any).logger?.info?.(`[stickers] expired file: ${asked.directPath ? 'recovered' : asked.reason}`);
    if (!asked.directPath) {
      throw new Error(FOR_GOOD.has(asked.reason) ? 'sticker_not_sendable' : 'sticker_send_failed');
    }
    answer = await target.evaluate(stickersRuntime,
      { ...request, soundPath: asked.soundPath, freshPath: asked.directPath });
    if (answer?.fileGone) throw new Error('sticker_not_sendable');
  }
  // stopped once more: nothing left, and that is no success
  if (answer?.soundPaths) throw new Error('sticker_send_failed');
  return answer;
}

async function run(req: Request, res: Response, request: Record<string, unknown>) {
  const target = page(req);
  if (!target) return res.status(503).json({ status: 'error', code: 'stickers_unavailable' });
  try {
    const response = await inPage(req, target, request);
    return res.status(200).json({ status: 'success', response });
  } catch (error: any) {
    // Native errors can carry numbers and names: only our own codes go out.
    const message = String(error?.message || '');
    // Anything else during a send (the page went away, say) may have come after
    // the sticker left: nobody knows, and saying "not sent" makes two of it.
    const code = [...KNOWN_ERRORS].find((known) => message.includes(known))
      || (request.action === 'send' ? 'sticker_unconfirmed' : 'stickers_failed');
    if (code === 'quoted_message_not_found') return missingReplyQuoteResponse(res);
    const status = code === 'sticker_message_not_found' || code === 'sticker_chat_not_found'
      ? 404 : code === 'sticker_not_sendable' || code === 'sticker_invalid' ? 422 : 503;
    return res.status(status).json({ status: 'error', code });
  }
}

function invalid(res: Response, code: string) {
  return res.status(400).json({ status: 'error', code });
}

export async function listFavoriteStickers(req: Request, res: Response) {
  return run(req, res, { action: 'list', kind: 'favorites' });
}

export async function listRecentStickers(req: Request, res: Response) {
  return run(req, res, { action: 'list', kind: 'recent' });
}

export async function sendStickerRoute(req: Request, res: Response) {
  const body = req.body || {};
  // statusConnection (the route's middleware) checks the recipient and hands
  // it on as a one-item list of its canonical id.
  const chatId = text(Array.isArray(body.phone) ? body.phone[0] : body.phone, 128);
  if (!CHAT.test(chatId)) return invalid(res, 'invalid_chat_id');
  const request: Record<string, unknown> = { action: 'send', chatId };
  if (body.messageId != null) {
    if (!MESSAGE.test(text(body.messageId, 256))) return invalid(res, 'invalid_message_id');
    request.messageId = body.messageId;
  } else {
    const sticker = cleanDescriptor(body.sticker);
    if (!sticker) return invalid(res, 'invalid_sticker');
    request.sticker = sticker;
  }
  if (body.quotedMessageId != null) {
    if (!MESSAGE.test(text(body.quotedMessageId, 256))) return invalid(res, 'invalid_message_id');
    request.quotedMessageId = body.quotedMessageId;
  }
  return run(req, res, request);
}

export async function setStickerFavorite(req: Request, res: Response) {
  const body = req.body || {};
  if (typeof body.favorite !== 'boolean') return invalid(res, 'invalid_favorite');
  const request: Record<string, unknown> = { action: 'favorite', favorite: body.favorite };
  if (body.messageId != null) {
    if (!MESSAGE.test(text(body.messageId, 256))) return invalid(res, 'invalid_message_id');
    request.messageId = body.messageId;
  } else {
    const sticker = cleanDescriptor(body.sticker);
    if (!sticker) return invalid(res, 'invalid_sticker');
    request.sticker = sticker;
  }
  return run(req, res, request);
}

export async function stickerFavoriteState(req: Request, res: Response) {
  const messageId = text((req.body || {}).messageId, 256);
  if (!MESSAGE.test(messageId)) return invalid(res, 'invalid_message_id');
  return run(req, res, { action: 'favorite-state', messageId });
}

export async function removeRecentSticker(req: Request, res: Response) {
  const id = text((req.body || {}).id, 128);
  if (!HASH.test(id)) return invalid(res, 'invalid_sticker');
  return run(req, res, { action: 'remove-recent', id });
}
