// WhatsApp scheduled messages ("Agendar mensagem") inside the page. Each
// exported function must be fully self-contained: Puppeteer serializes only
// the function's own text into the WhatsApp page.
//
// Read from WhatsApp Web's own source over CDP (WinZapp's HeadlessChrome,
// 2026-12-06, 2.3000.x, wa-js 4.8.5), not guessed:
//  - scheduling is client side: WAWebSendScheduledMsgAction.
//    sendScheduledTextMsgToChat({chat, text, scheduledTimestampS, options,
//    addSystemBubble}) encrypts the message (AES-GCM, a random 32-byte
//    "reveal key") and sends a conditionalRevealMessage (SCHEDULED_MESSAGE)
//    whose stanza <meta type="scheduled_message" st="<unix seconds>"> carries
//    the reveal key; the server keeps it and, at the time, delivers the
//    message (a mex notification NotificationScheduledMessagePost/Reveal,
//    handled by WAWebScheduledMsgMexNotificationHandlers, which adds the
//    ordinary message to the chat);
//  - a photo or video: WAWebSendScheduledMsgAction.sendScheduledMediaMsgToChat({
//    chat, medias: [{media}], scheduledTimestampS, addSystemBubble}) where media
//    is an AttachMedia ({id, type, caption, state, mediaPrep, sendToChat}); only
//    "image" and "video" (WAWebScheduledMsgConstants.SCHEDULABLE_MEDIA_TYPES),
//    one per scheduling (MAX_MEDIA_MSGS_TO_SCHEDULE), never view once, gated by
//    the AB prop scheduled_messages_photo_video_sender_enabled
//    (isScheduledMediaAvailableForChat). The action returns nothing: it is told
//    to have worked by the new row in the reveal-key store. Read and tried over
//    CDP on 2026-12-12 against the account's own chat. A pending media row's
//    msgData is the message with caption, type ("image" | "video") and the
//    thumbnail in `body`;
//  - the window comes from AB props (WAWebScheduledMessagesGatingUtils:
//    min 600 s, max 1209600 s = 14 days, on 2026-12-06), at most 30 pending
//    per chat (WAWebScheduledMsgConstants.SCHEDULED_MSG_MAX_PER_CHAT);
//  - what is pending is the reveal-key store, read with
//    WAWebScheduledMsgStore.getScheduledMsgDataForChat(chatJid) ->
//    [{msgId, status ("PENDING"|"FAILED"), scheduledTimestampS, isLocalOnly,
//    msgData: {body, ...}}]; the pending message is never in chat.msgs;
//  - WAWebUnscheduleMsgAction.unscheduleMsgAction(chatWid, msgId) sends the
//    unschedule protocol message and deletes the reveal key.

const LOADABLE = 'WAWebScheduledMessagesListLoadable';

export async function scheduleMessage(request: any) {
  const root = globalThis as any;
  const req = (name: string): any => { try { return root.require(name); } catch (_) { return undefined; } };
  const chatId = String(request?.chatId || '');
  const text = String(request?.text || '');
  const when = Number(request?.scheduledTime) || 0;
  const media = request?.media;
  if (!chatId || (!media && !text.trim()) || !when) return { ok: false, error: 'schedule_invalid' };
  try { await req('JSResourceForInteraction')(LOADABLE).__setRef('WinZapp').load(); } catch (_) { /* may already be there */ }
  const send = req('WAWebSendScheduledMsgAction')?.sendScheduledTextMsgToChat;
  const store = req('WAWebScheduledMsgStore');
  const gating = req('WAWebScheduledMessagesGatingUtils');
  const toJid = req('WAWebWidToJid')?.widToChatJid;
  const sendMedia = req('WAWebSendScheduledMsgAction')?.sendScheduledMediaMsgToChat;
  if ((media ? typeof sendMedia !== 'function' : typeof send !== 'function')
      || typeof store?.getScheduledMessagesForChat !== 'function' || typeof toJid !== 'function') {
    return { ok: false, error: 'schedule_unavailable' };
  }
  const chat = await root.WPP?.chat?.find?.(chatId);
  if (!chat) return { ok: false, error: 'chat_not_found' };
  const availability = req('WAWebIsScheduledMessagesAvailableForChat');
  const available = media ? availability?.isScheduledMediaAvailableForChat : availability?.isScheduledMessagesAvailableForChat;
  if (typeof available === 'function' && !available(chat)) return { ok: false, error: 'schedule_unavailable' };
  const now = Math.floor(Date.now() / 1000);
  const min = Number(gating?.getScheduledMessagesMinDurationSeconds?.()) || 600;
  const max = Number(gating?.getScheduledMessagesMaxDurationSeconds?.()) || 1209600;
  if (when < now + min || when > now + max) {
    return { ok: false, error: 'schedule_out_of_window', min, max };
  }
  const jid = toJid(chat.id);
  if (await store.isChatAtScheduleLimit(jid)) return { ok: false, error: 'schedule_limit' };
  const before = new Set((await store.getScheduledMessagesForChat(jid)).map((r: any) => r.msgId));
  if (media) {
    const wa = root.WPP?.whatsapp;
    const prepRawMedia = req('WAWebPrepRawMedia')?.prepRawMedia;
    if (typeof prepRawMedia !== 'function' || !wa?.OpaqueData?.createFromData) {
      return { ok: false, error: 'schedule_unavailable' };
    }
    if (media.type !== 'image' && media.type !== 'video') return { ok: false, error: 'schedule_invalid' };
    let file: any;
    try {
      const raw = atob(String(media.base64 || ''));
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
      file = new File([bytes], String(media.filename || media.type), { type: String(media.mimetype || '') });
    } catch (_) {
      return { ok: false, error: 'schedule_invalid' };
    }
    const opaque = await wa.OpaqueData.createFromData(file, file.type);
    const prep = prepRawMedia(opaque, media.type === 'image' ? { maxDimension: 1600 } : {});
    await prep.waitForPrep();
    const attach = {
      id: 'winzapp-' + Date.now(), type: media.type, caption: text, state: 'ok',
      mimetype: file.type, filename: file.name, mediaPrep: prep,
      sendToChat: (a: any) => (prep.sendToChat.length === 1 ? prep.sendToChat(a) : prep.sendToChat(a.chat, a.options)),
    };
    await sendMedia({ chat, medias: [{ media: attach }], scheduledTimestampS: when, addSystemBubble: true });
  } else {
    const sent = await send({ chat, text, scheduledTimestampS: when, addSystemBubble: true, options: {} });
    if (!sent) return { ok: false, error: 'schedule_failed' };
  }
  let made: any[] = [];
  for (let attempt = 0; attempt < (media ? 5 : 1); attempt++) {
    made = (await store.getScheduledMessagesForChat(jid)).filter((r: any) => !before.has(r.msgId));
    if (made.length) break;
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
  if (media && !made.length) return { ok: false, error: 'schedule_failed' };
  return { ok: true, id: made.length ? String(made[made.length - 1].msgId) : '' };
}

export async function readScheduledMessages(request: any) {
  const root = globalThis as any;
  const req = (name: string): any => { try { return root.require(name); } catch (_) { return undefined; } };
  const chatId = String(request?.chatId || '');
  const store = req('WAWebScheduledMsgStore');
  const toJid = req('WAWebWidToJid')?.widToChatJid;
  if (typeof store?.getScheduledMsgDataForChat !== 'function' || typeof toJid !== 'function') {
    return { ok: false, error: 'schedule_unavailable' };
  }
  const chat = await root.WPP?.chat?.find?.(chatId);
  if (!chat) return { ok: false, error: 'chat_not_found' };
  const rows = await store.getScheduledMsgDataForChat(toJid(chat.id));
  const items = rows.map((r: any) => ({
    id: String(r.msgId),
    // a photo or video keeps its thumbnail in `body`: its text is the caption
    kind: r.msgData?.type === 'image' || r.msgData?.type === 'video' ? r.msgData.type : 'text',
    text: String(r.msgData?.type === 'image' || r.msgData?.type === 'video'
      ? (r.msgData?.caption ?? '') : (r.msgData?.body ?? '')),
    scheduledTime: Number(r.scheduledTimestampS) || 0,
    status: r.status === 'FAILED' ? 'failed' : 'pending',
  }));
  return { ok: true, items };
}

export async function unscheduleMessage(request: any) {
  const root = globalThis as any;
  const req = (name: string): any => { try { return root.require(name); } catch (_) { return undefined; } };
  const chatId = String(request?.chatId || '');
  const messageId = String(request?.messageId || '');
  const unschedule = req('WAWebUnscheduleMsgAction')?.unscheduleMsgAction;
  const keys = req('WAWebScheduledMsgRevealKeyStore');
  if (typeof unschedule !== 'function' || typeof keys?.getRevealKeyByMsgId !== 'function') {
    return { ok: false, error: 'schedule_unavailable' };
  }
  const chat = await root.WPP?.chat?.find?.(chatId);
  if (!chat) return { ok: false, error: 'chat_not_found' };
  const record = await keys.getRevealKeyByMsgId(messageId);
  if (!record) return { ok: false, error: 'schedule_not_found' };
  await unschedule(chat.id, messageId, { shouldLogTap: false });
  return { ok: true };
}
