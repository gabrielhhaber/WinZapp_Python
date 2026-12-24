// Self-contained: Puppeteer serializes this function into the WhatsApp page,
// so every helper lives inside it. JavaScript syntax lets the Node tests run
// the exact browser function against a fake page.
//
// Favourites, recent stickers and sending a sticker that is already on
// WhatsApp's servers (a favourite, a recent one, one from the sticker store or
// one received in a chat) go through WhatsApp Web's own modules, the same
// ones its sticker panel uses: WAWebSendStickerAction.sendStickerToChat keeps
// a sticker's sound (stickerAudio) and uploads nothing it does not have to.
//
// A sticker whose file left the server is not sent: the answer is {fileGone,
// soundPaths}. The route then asks the phone for the file of a received one and
// sends it again with the new link (`freshPath`), as the Neonize bridge does
// (neonize_bridge/sticker_files.py).
//
// Nor is one with sound sent before the route knows its sound is still there:
// the answer is {soundPaths, mayBeMute}, every address known of it (the copy
// WhatsApp Web holds and the sticker asked for can have different ones), and
// the route asks again with the `soundPath` to use, "" for none.
// WhatsApp Web looks at the picture only, and the two do not leave the server
// together (measured on 31 received ones, 2026-12-24: the picture alone was
// there for 2, the sound alone for 2).
export async function stickersRuntime(request) {
  const wpp = globalThis['WPP'];
  const load = (name) => {
    try {
      if (typeof wpp?.loader?.loadModule === 'function') {
        const found = wpp.loader.loadModule(name);
        if (found) return found;
      }
    } catch (_) { /* fall through to require */ }
    try {
      return typeof globalThis.require === 'function' ? globalThis.require(name) : undefined;
    } catch (_) {
      return undefined;
    }
  };
  const fail = (code) => { throw new Error(code); };
  const text = (value) => (typeof value === 'string' ? value : '');
  const number = (value) => (Number.isFinite(Number(value)) ? Number(value) : 0);
  const prop = (model, name) => {
    if (model == null) return undefined;
    const direct = model[name];
    if (direct !== undefined) return direct;
    return model.attributes ? model.attributes[name] : undefined;
  };
  const items = (collection) => {
    if (!collection) return [];
    if (typeof collection.getModelsArray === 'function') return collection.getModelsArray();
    if (typeof collection.toArray === 'function') return collection.toArray();
    return Array.isArray(collection.models) ? collection.models : [];
  };

  const Model = load('WAWebStickerModel')?.StickerModel;
  const favorites = load('WAWebFavoriteStickerCollection')?.FavoriteStickerCollection;
  const favoriteAction = load('WAWebFavoriteStickerAction');
  const recents = load('WAWebRecentStickerCollectionMd')?.RecentStickerCollectionMd;
  const recentAction = load('WAWebRecentStickerAction');
  const bridge = load('WAWebStickerBridgeApi')?.StickerBridgeApi;
  const sendSticker = load('WAWebSendStickerAction')?.sendStickerToChat;
  const soundLink = load('WAWebStickerSoundLink');
  if (typeof Model !== 'function' || !favorites || !recents || !favoriteAction
      || typeof sendSticker !== 'function') {
    fail('stickers_unavailable');
  }

  const sound = (audio) => {
    if (!audio || typeof audio !== 'object') return null;
    const out = {
      directPath: text(prop(audio, 'directPath')),
      deprecatedMms3Url: text(prop(audio, 'deprecatedMms3Url')),
      mediaKey: text(prop(audio, 'mediaKey')),
      mediaKeyTimestamp: number(prop(audio, 'mediaKeyTimestamp')),
      filehash: text(prop(audio, 'filehash')),
      encFilehash: text(prop(audio, 'encFilehash')),
      size: number(prop(audio, 'size')),
      mimetype: text(prop(audio, 'mimetype')),
      duration: number(prop(audio, 'duration')),
    };
    return (out.directPath || out.deprecatedMms3Url) && out.mediaKey ? out : null;
  };

  // The link WhatsApp Web downloads a model's file from. A recent sticker keeps
  // its address only here, not on the model.
  const downloadEntry = (sticker) => {
    try {
      return prop(sticker, 'mediaObject')?.entries?.getDownloadEntry?.(true) || null;
    } catch (_) {
      return null;
    }
  };

  // A StickerModel (or a sticker message) as WinZapp's descriptor.
  const describe = (sticker) => {
    const media = prop(sticker, 'mediaData') || {};
    const flag = (name) => Boolean(prop(sticker, name) || prop(media, name));
    const emojis = prop(sticker, 'emojis') || prop(media, 'emojis');
    const entry = downloadEntry(sticker);
    const field = (name) => text(prop(sticker, name)) || text(prop(entry, name));
    const out: any = {
      id: text(prop(sticker, 'filehash')) || text(prop(sticker, 'id')),
      filehash: text(prop(sticker, 'filehash')),
      encFilehash: field('encFilehash'),
      directPath: field('directPath'),
      deprecatedMms3Url: field('deprecatedMms3Url'),
      mediaKey: field('mediaKey'),
      mediaKeyTimestamp: number(prop(sticker, 'mediaKeyTimestamp')) || number(prop(entry, 'mediaKeyTimestamp')),
      mimetype: text(prop(sticker, 'mimetype')),
      width: number(prop(sticker, 'width')),
      height: number(prop(sticker, 'height')),
      size: number(prop(sticker, 'size')),
      isAnimated: flag('isAnimated'),
      isLottie: flag('isLottie'),
      isAvatar: flag('isAvatar'),
      isAiSticker: flag('isAiSticker'),
      premium: number(prop(sticker, 'stickerPremiumStatus') ?? prop(media, 'stickerPremiumStatus')),
      emojis: Array.isArray(emojis) ? emojis.filter((e) => typeof e === 'string') : [],
      accessibilityLabel: text(prop(sticker, 'accessibilityLabel') || prop(media, 'accessibilityLabel')),
      packId: text(prop(sticker, 'stickerPackId') || prop(media, 'stickerPackId')),
      packName: text(prop(sticker, 'stickerPackName') || prop(media, 'stickerPackName')),
      packPublisher: text(prop(sticker, 'stickerPackPublisher') || prop(media, 'stickerPackPublisher')),
    };
    // A favourite keeps only the file's fields: a Lottie one is known by
    // its mimetype.
    if (out.mimetype === 'application/was') {
      out.isLottie = true;
      out.isAnimated = true;
    }
    const linked = soundLink?.getLinkedStickerAudio
      ? soundLink.getLinkedStickerAudio(sticker) : prop(sticker, 'stickerAudio');
    const audio = sound(linked);
    if (audio) out.stickerAudio = audio;
    return out;
  };

  const ready = async (collection, restore) => {
    if (collection._hasInitializedFromCache === false && typeof bridge?.[restore] === 'function') {
      await bridge[restore]();
    }
  };

  const message = async (id) => {
    if (typeof wpp?.chat?.getMessageById !== 'function') fail('stickers_unavailable');
    const found = await wpp.chat.getMessageById(id).catch(() => null);
    if (!found || prop(found, 'type') !== 'sticker') fail('sticker_message_not_found');
    return found;
  };

  // The StickerModel to send or favourite: the one WhatsApp Web already holds
  // when it is a favourite or a recent sticker, else one built from the
  // descriptor (a store sticker) or from the sticker message.
  const heldCopy = (id) => favorites.get?.(id)?.sticker || recents.get?.(id)?.sticker;
  const modelFrom = (descriptor: any, fresh = false) => {
    const id = text(descriptor.filehash) || text(descriptor.id);
    const held = fresh ? null : heldCopy(id);
    // A held copy without a sound must not drop the one the descriptor brings
    // (a sticker sent before without it sits among the recent ones).
    const wanted = sound(descriptor.stickerAudio);
    if (held && (!wanted || sound(prop(held, 'stickerAudio')))) return held;
    const model = new Model({
      id,
      filehash: id,
      encFilehash: text(descriptor.encFilehash),
      directPath: text(descriptor.directPath),
      deprecatedMms3Url: text(descriptor.deprecatedMms3Url) || undefined,
      mediaKey: text(descriptor.mediaKey),
      mediaKeyTimestamp: number(descriptor.mediaKeyTimestamp) || undefined,
      mimetype: text(descriptor.mimetype) || 'image/webp',
      width: number(descriptor.width) || 512,
      height: number(descriptor.height) || 512,
      size: number(descriptor.size) || undefined,
      isAvatar: Boolean(descriptor.isAvatar),
      stickerPackId: text(descriptor.packId) || undefined,
      stickerPackName: text(descriptor.packName) || undefined,
      stickerPackPublisher: text(descriptor.packPublisher) || undefined,
      stickerAudio: sound(descriptor.stickerAudio) || undefined,
    });
    const flags: any = {};
    for (const name of ['isAnimated', 'isLottie', 'isAiSticker']) {
      if (descriptor[name]) flags[name] = true;
    }
    if (Array.isArray(descriptor.emojis) && descriptor.emojis.length) flags.emojis = descriptor.emojis;
    if (text(descriptor.accessibilityLabel)) flags.accessibilityLabel = descriptor.accessibilityLabel;
    if (typeof model.mediaData?.set === 'function' && Object.keys(flags).length) {
      model.mediaData.set(flags);
    }
    return model;
  };

  // Has the model its file? Bounded, so that a slow server ends the send before
  // anything leaves instead of outlasting the client's wait.
  const fetchFile = async (model) => {
    let timer: any;
    const late = new Promise((resolve) => { timer = setTimeout(() => resolve('late'), 30000); });
    try {
      if (typeof model.downloadMedia === 'function') {
        const done = Promise.resolve(model.downloadMedia(false)).catch(() => null);
        if (await Promise.race([done, late]) === 'late') fail('sticker_send_failed');
      }
    } finally {
      clearTimeout(timer);
    }
    const stage = prop(prop(model, 'mediaObject'), 'downloadStage');
    return stage == null || stage === 'RESOLVED';
  };

  // WhatsApp Web holds one media object per file and marks the link that failed
  // as off the server, for every model of that file. Its own answer from the
  // phone (WAWebMediaObject.rmr) changes the link and the mark; so does this.
  const renewLink = (model, wanted, oldUrl) => {
    const entry = prop(model, 'mediaObject')?.entries?.updateEntry?.({
      deprecatedMms3Url: oldUrl || undefined,
      encFilehash: text(wanted.encFilehash), directPath: wanted.directPath });
    entry?.markWhetherOnServer?.(true);
  };

  // The model sent takes the link its file came from. A file renewed before is
  // at hand while its message still has the dead link; and the copy WhatsApp
  // Web holds can be of another upload, with another key and a dead link of its
  // own, while the file at hand is the one `wanted` points to.
  const withCurrentLink = (model, wanted) => {
    const entry = downloadEntry(model);
    const link = text(prop(entry, 'directPath'));
    const isOf = (sticker) => Boolean(text(sticker.encFilehash))
      && prop(entry, 'encFilehash') === sticker.encFilehash
      && prop(entry, 'mediaKey') === sticker.mediaKey;
    let known = describe(model);
    if (!isOf(known) && isOf(wanted)) {
      model = modelFrom(wanted, true);
      known = describe(model);
    }
    if (!link || link === known.directPath || !isOf(known)) return model;
    return modelFrom({ ...known, directPath: link,
      deprecatedMms3Url: text(prop(entry, 'deprecatedMms3Url')) }, true);
  };

  const action = request?.action;
  if (action === 'list') {
    const favoriteList = request.kind === 'favorites';
    const collection = favoriteList ? favorites : recents;
    await ready(collection, favoriteList ? 'restoreFavoriteStickers' : 'restoreRecentStickers');
    return items(collection)
      .map((entry) => prop(entry, 'sticker'))
      .filter(Boolean)
      .map(describe)
      .filter((d) => d.filehash && d.mediaKey && (d.directPath || d.deprecatedMms3Url));
  }

  if (action === 'favorite-state') {
    await ready(favorites, 'restoreFavoriteStickers');
    const msg = await message(request.messageId);
    return { favorite: Boolean(favoriteAction.isStickerFilehashFavorited?.(prop(msg, 'filehash'))) };
  }

  if (action === 'favorite') {
    await ready(favorites, 'restoreFavoriteStickers');
    const want = Boolean(request.favorite);
    if (request.messageId) {
      const msg = await message(request.messageId);
      if (want) await favoriteAction.addStickerMsgsToFavorites([msg]);
      else await favoriteAction.removeStickerMsgFromFavorites(msg);
      return { favorite: want };
    }
    const model = modelFrom(request.sticker || {});
    if (want) await favoriteAction.addStickerToFavorites(model);
    else await favoriteAction.removeStickerFromFavorites(model);
    return { favorite: want };
  }

  if (action === 'remove-recent') {
    await ready(recents, 'restoreRecentStickers');
    if (!recents.get?.(request.id)) return { removed: false };
    await recentAction.removeStickerFromRecent({ id: request.id });
    return { removed: true };
  }

  if (action === 'send') {
    if (typeof wpp?.chat?.find !== 'function') fail('stickers_unavailable');
    await ready(favorites, 'restoreFavoriteStickers');
    await ready(recents, 'restoreRecentStickers');
    const chat = await wpp.chat.find(request.chatId).catch(() => null);
    if (!chat) fail('sticker_chat_not_found');
    let quoted: any = null;
    if (request.quotedMessageId) {
      // A reply that lost its quote says something else: it is not sent.
      try {
        quoted = await wpp.chat.getMessageById(request.quotedMessageId);
      } catch (error: any) {
        if (error?.code !== 'msg_not_found') fail('sticker_send_failed');
      }
      if (!quoted) fail('quoted_message_not_found');
    }
    const wanted = request.messageId
      ? describe(await message(request.messageId)) : request.sticker || {};
    const oldUrl = text(wanted.deprecatedMms3Url);
    if (request.freshPath) {
      wanted.directPath = request.freshPath;
      wanted.deprecatedMms3Url = '';
    }
    let model = modelFrom(wanted, Boolean(request.freshPath));
    if (request.freshPath) renewLink(model, wanted, oldUrl);
    if (!text(model.filehash) || !text(model.mediaKey)) fail('sticker_invalid');
    // The file must be at hand: WhatsApp Web uploads it again when its keys
    // are old (the panel downloads what it shows). A file the server no
    // longer has (an old favourite) leaves the media NEED_POKE, and a send
    // then only makes a message that fails in the chat: refuse it instead.
    let atHand = await fetchFile(model);
    if (!atHand && text(wanted.directPath) && text(wanted.mediaKey)
        && describe(model).directPath !== wanted.directPath) {
      // The copy WhatsApp Web holds has an older link than the one asked for.
      model = modelFrom(wanted, true);
      atHand = await fetchFile(model);
    }
    const address = (audio) => audio.directPath || audio.deprecatedMms3Url;
    const addresses = (list) => [...new Set(list.map(address))];
    const asked = sound(wanted.stickerAudio);
    const copy = heldCopy(model.filehash);
    const copied = copy ? describe(copy).stickerAudio : null;
    if (!atHand) {
      return { fileGone: true, soundPaths: asked ? addresses([asked, copied].filter(Boolean)) : [] };
    }
    model = withCurrentLink(model, wanted);
    const own = describe(model).stickerAudio;
    const sounds = [own, asked, copied].filter(Boolean);
    if (sounds.length) {
      const chosen = sounds.find((audio) => address(audio) === request.soundPath);
      if (!chosen && request.soundPath !== '') {
        return { soundPaths: addresses(sounds), mayBeMute: !asked };
      }
      if (chosen !== own) {
        model = modelFrom({ ...describe(model), stickerAudio: chosen }, true);
        if (!(await fetchFile(model))) fail('sticker_send_failed');
      }
    }
    const withSound = Boolean(describe(model).stickerAudio);
    let sentId = '';
    const options: any = {
      stickerSendOrigin: 1,
      onMsgKeyCreated: (key) => { sentId = key?._serialized || String(key || ''); },
    };
    if (quoted) options.quotedMsg = quoted;
    // WAWebMediaPrepSendToChat answers {messageSendResult, msg}. From here on a
    // failure is "not sent" only when WhatsApp Web's answer says so.
    let result: any = null;
    try {
      result = await sendSticker(chat, model, options);
    } catch (_) {
      fail('sticker_unconfirmed');
    }
    const outcome = String(result?.messageSendResult ?? '');
    if (outcome !== 'OK') {
      const refused = { ERROR_CANCELLED: 'sticker_not_sendable',
        ERROR_UPLOAD: 'sticker_send_failed', ERROR_EXPIRED: 'sticker_send_failed' };
      fail(refused[outcome] || 'sticker_unconfirmed');
    }
    const sent = prop(result?.msg, 'id');
    return {
      id: sentId || text(sent?._serialized) || (sent ? String(sent) : ''),
      withSound,
    };
  }

  return fail('invalid_sticker_action');
}
