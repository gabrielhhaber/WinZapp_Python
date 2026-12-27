// WinZapp patch: opens a media the phone uploaded again (see mediaReuploadBridge.ts).
import axios from 'axios';
import { createDecipheriv, createHmac, hkdfSync } from 'crypto';

import { onWhatsappHost } from './mediaAddress';
import { askPhoneForMediaInPage, installMediaReuploadInPage } from './mediaReuploadBridge';

const KINDS = { image: 'Image', sticker: 'Image', video: 'Video', ptv: 'Video', gif: 'Video',
  audio: 'Audio', ptt: 'Audio', document: 'Document' };

/**
 * The plain file of what the phone uploaded, its signature checked first, or
 * null. The library's magix() does not check it, and a phone that ignored
 * keepMediaKey would then have noise saved as the user's photo.
 */
export function openUploaded(encrypted, mediaKey, type) {
  const kind = KINDS[String(type || '').toLowerCase()];
  if (!kind || encrypted.length <= 10) return null;
  const keys = Buffer.from(hkdfSync('sha256', Buffer.from(mediaKey, 'base64'),
    Buffer.alloc(32), `WhatsApp ${kind} Keys`, 112));
  const body = encrypted.subarray(0, encrypted.length - 10);
  const mac = createHmac('sha256', keys.subarray(48, 80))
    .update(keys.subarray(0, 16)).update(body).digest().subarray(0, 10);
  if (!mac.equals(encrypted.subarray(encrypted.length - 10))) return null;
  const decipher = createDecipheriv('aes-256-cbc', keys.subarray(16, 48), keys.subarray(0, 16));
  return Buffer.concat([decipher.update(body), decipher.final()]);
}

/**
 * How long the phone may take to answer a request `elapsedMs` old: the client
 * reads for 60 s (main_window/media.py) and the file is still to be downloaded.
 */
export function phoneWait(elapsedMs) {
  return Math.min(30000, Math.max(5000, 50000 - elapsedMs));
}

/**
 * What the phone answers about a message's file: {directPath, mediaKey, type}
 * of the new upload, or {reason}. `media` is what the caller knows of it.
 */
export async function askPhoneForMedia(client, messageId, media, elapsedMs = 0) {
  const noPort = messageId.replace(/:\d+@/, '@');
  const ids = Array.from(new Set([noPort, messageId, noPort.split('_').slice(0, 3).join('_')]));
  const key = media?.mediaKey;
  await client.page.evaluate(installMediaReuploadInPage);
  const asked = await client.page.evaluate(askPhoneForMediaInPage, {
    ids, mediaKey: key && typeof key !== 'string' ? Buffer.from(key).toString('base64') : key || null,
    type: String(media?.type || '').replace(/Message$/, ''), waitMs: phoneWait(elapsedMs) });
  if (!asked?.directPath) return { reason: asked?.reason || 'failed' };
  // without the slash it would become part of the host's name
  return String(asked.directPath).startsWith('/') ? asked : { reason: 'failed' };
}

/**
 * {buffer} of a message's file from the phone, or {reason}. `media` is what the
 * caller knows of it (mediaKey, type). Never throws, never logs an id.
 */
export async function recoverMediaFromPhone(client, messageId, media, logger, elapsedMs = 0) {
  const done = (answer) => {
    logger?.info?.(`[media-reupload] ${answer.buffer ? 'recovered' : answer.reason}`);
    return answer;
  };
  try {
    const asked: any = await askPhoneForMedia(client, messageId, media, elapsedMs);
    if (!asked.directPath) return done({ reason: asked.reason });
    const response = await axios.get(onWhatsappHost(asked.directPath),
      { responseType: 'arraybuffer', timeout: 120000, headers: { origin: 'https://web.whatsapp.com/' } });
    const buffer = openUploaded(Buffer.from(response.data), asked.mediaKey, asked.type);
    return done(buffer ? { buffer } : { reason: 'unreadable' });
  } catch (error: any) {
    return done({ reason: `failed ${error?.name || ''}`.trim() });
  }
}
