// WinZapp patch: a media whose link expired, recovered from the phone.
//
// WhatsApp Web asks the account's phone to upload the file again, but without
// ServerErrorReceipt.keepMediaKey (field 2, which its own schema has and it never
// sets) the phone encrypts the new upload under a random key that its answer
// does not carry, and no linked device can open it. Measured on 2026-12-23: 0 of
// 15 files opened without the field, and every one the phone still had with it
// (issue #1254). The Neonize engine sends it from whatsmeow (patch 0020). This is
// the page's side; mediaReupload.ts downloads and opens the file.
import { installMessageStatePageBridge } from './messageStatePageBridge';

/** Makes every request of the page, WhatsApp Web's own included, ask for the key to be kept. */
export function installMediaReuploadInPage() {
  const win = globalThis['window'];
  try {
    const load = win['require'];
    const retry = load('WAWebCryptoMediaRetry');
    const spec = load('WAWebProtobufsMmsRetry.pb')?.ServerErrorReceiptSpec;
    if (typeof retry?.encryptServerErrorReceipt !== 'function' || !spec) return false;
    if (retry.encryptServerErrorReceipt['__winzappKeepsKey']) return true;
    const original = retry.encryptServerErrorReceipt;
    const encrypt = async (mediaKey, stanzaId, givenIv) => {
      try {
        const key = await load('WACryptoHkdf').extractAndExpand(
          mediaKey, 'WhatsApp Media Retry Notification', 32);
        const iv = givenIv ? givenIv.slice()
          : globalThis['crypto'].getRandomValues(new Uint8Array(12));
        const receipt = new (load('WABinary').Binary)();
        load('encodeProtobuf').encodeProtobuf(spec, { stanzaId, keepMediaKey: true }, receipt);
        const ciphertext = await load('WACryptoAesGcm').gcmEncrypt(
          key, iv, receipt.readByteArrayView(), stanzaId);
        return { ciphertext, iv };
      } catch (_) {
        return original(mediaKey, stanzaId, givenIv);
      }
    };
    encrypt['__winzappKeepsKey'] = true;
    retry.encryptServerErrorReceipt = encrypt;
    return retry.encryptServerErrorReceipt === encrypt;
  } catch (_) {
    return false; // its modules are not loaded yet: the bridge tries again
  }
}

/**
 * Asks the phone for the file of a message: {directPath, mediaKey, type}, or
 * {reason}: 'not_found' (nothing to ask with), 'gone' (the phone no longer has
 * the file), 'no_answer', 'failed'.
 *
 * WhatsApp Web keeps the new path of a re-upload even when it could not open the
 * file, and from then on never asks again for that message; and it does not
 * hold every message the client does. Asking here depends on neither: a message
 * the page does not hold is stood in for by its id and the client's media key.
 */
export async function askPhoneForMediaInPage({ ids, mediaKey, type, waitMs }) {
  const win = globalThis['window'];
  const load = win['require'];
  let msg: any = null;
  for (const id of ids) {
    if (!msg) msg = await win['WPP'].chat.getMessageById(id).catch(() => null);
  }
  if (!msg?.mediaKey) {
    if (!mediaKey) return { reason: 'not_found' };
    try {
      msg = new (win['WPP'].whatsapp.MsgModel)({
        id: load('WAWebMsgKey').fromString(ids[0]), mediaKey, type });
      if (!load('WAWebFrontendMsgGetters').getMaybeChat(msg)) return { reason: 'not_found' };
    } catch (_) {
      return { reason: 'not_found' };
    }
  }
  const manager = load('WAWebRequestMediaReuploadManager').RequestMediaReuploadManager;
  let timer;
  const silence = new Promise(resolve => { timer = setTimeout(() => resolve(null), waitMs); });
  let answer: any;
  try {
    answer = await Promise.race([manager.requestMediaReupload(msg), silence]);
  } finally {
    clearTimeout(timer);
  }
  if (!answer) {
    // left there, the unanswered request would be handed to every later caller
    manager.rmrRequests_TESTONLY?.()?.delete?.(msg.id.id);
    return { reason: 'no_answer' };
  }
  if (answer.directPath) return { directPath: answer.directPath, mediaKey: msg.mediaKey, type: msg.type };
  const results = load('WAWebProtobufsMmsRetry.pb').MediaRetryNotification$ResultType;
  return { reason: answer.result === results.NOT_FOUND ? 'gone' : 'failed' };
}

/** The page helper brings the installation back after a reload; nothing is ever emitted. */
export async function installMediaReuploadBridge(client, io, logger) {
  return installMessageStatePageBridge(client, io, logger,
    '__winzappOnMediaReupload', 'media-reupload', installMediaReuploadInPage, () => null);
}
