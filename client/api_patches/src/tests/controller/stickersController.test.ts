import axios from 'axios';

import {
  cleanDescriptor, listFavoriteStickers, removeRecentSticker, sendStickerRoute,
  setStickerFavorite, stickerFavoriteState,
} from '../../controller/stickersController';
import { stickersRuntime } from '../../util/stickersRuntime';

jest.mock('axios');

const KEY = 'a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=';
const HASH = 'l7Hhf6SsjopT9uek4eyeZsqM7m9l9q8B0plwMcm3VqE=';

function response() {
  const res: any = { statusCode: 0, body: null };
  res.status = (code: number) => { res.statusCode = code; return res; };
  res.json = (body: unknown) => { res.body = body; return res; };
  return res;
}

function request(body: unknown, evaluate = jest.fn().mockResolvedValue({ id: 'true_1@c.us_X' })) {
  return { body, client: { page: { isClosed: () => false, evaluate } } } as any;
}

const sticker = { filehash: HASH, mediaKey: KEY, directPath: '/v/t62/x', encFilehash: HASH,
  mimetype: 'image/webp', emojis: ['😂'], junk: 'dropped',
  stickerAudio: { directPath: '/v/t62/s', mediaKey: KEY, mimetype: 'audio/ogg; codecs=opus', size: 4096 } };

describe('sticker routes', () => {
  it('sends a descriptor checked field by field, sound included', async () => {
    const req = request({ phone: '5511999999999@c.us', sticker });
    const res = response();
    await sendStickerRoute(req, res);
    expect(res.statusCode).toBe(200);
    const sent = req.client.page.evaluate.mock.calls[0][1];
    expect(sent.action).toBe('send');
    expect(sent.sticker.junk).toBeUndefined();
    expect(sent.sticker.stickerAudio.directPath).toBe('/v/t62/s');
    expect(sent.sticker.emojis).toEqual(['😂']);
  });

  it('sends a received sticker by its message id', async () => {
    const req = request({ phone: '1203@g.us', messageId: 'false_1203@g.us_ABC_5511@c.us' });
    const res = response();
    await sendStickerRoute(req, res);
    expect(req.client.page.evaluate.mock.calls[0][1]).toEqual({
      action: 'send', chatId: '1203@g.us', messageId: 'false_1203@g.us_ABC_5511@c.us' });
  });

  it('takes the recipient statusConnection hands on as a list', async () => {
    const req = request({ phone: ['1203@g.us'], isGroup: true, sticker });
    const res = response();
    await sendStickerRoute(req, res);
    expect(res.statusCode).toBe(200);
    expect(req.client.page.evaluate.mock.calls[0][1].chatId).toBe('1203@g.us');
  });

  it.each([
    [{ phone: 'x', sticker }],
    [{ phone: '1@c.us' }],
    [{ phone: '1@c.us', sticker: { ...sticker, mediaKey: 'short' } }],
    [{ phone: '1@c.us', sticker: { ...sticker, directPath: 'file:///etc' } }],
    [{ phone: '1@c.us', sticker: { ...sticker, directPath: 'https://mmg.whatsapp.net/v/x' } }],
    [{ phone: '1@c.us', messageId: '1;drop' }],
  ])('refuses unsafe input %p before touching the page', async body => {
    const req = request(body);
    const res = response();
    await sendStickerRoute(req, res);
    expect(res.statusCode).toBe(400);
    expect(req.client.page.evaluate).not.toHaveBeenCalled();
  });

  it('only our own error codes leave the page', async () => {
    const evaluate = jest.fn().mockRejectedValue(new Error('5511999999999 sticker_not_sendable'));
    const res = response();
    await sendStickerRoute(request({ phone: '1@c.us', sticker }, evaluate), res);
    expect(res.statusCode).toBe(422);
    expect(res.body).toEqual({ status: 'error', code: 'sticker_not_sendable' });
  });

  it.each([
    ['Execution context was destroyed', 503, 'sticker_unconfirmed'],
    ['sticker_send_failed', 503, 'sticker_send_failed'],
    ['quoted_message_not_found', 500, 'quoted_message_not_found'],
  ])('a send that ends with %p', async (message, status, code) => {
    const res = response();
    await sendStickerRoute(request({ phone: '1@c.us', sticker }, jest.fn().mockRejectedValue(new Error(message))), res);
    expect([res.statusCode, res.body.code]).toEqual([status, code]);
  });

  it('favourites and lists go to the page with their action', async () => {
    const evaluate = jest.fn().mockResolvedValue([]);
    await listFavoriteStickers(request({}, evaluate), response());
    await setStickerFavorite(request({ favorite: true, messageId: 'false_1@c.us_A' }, evaluate), response());
    await stickerFavoriteState(request({ messageId: 'false_1@c.us_A' }, evaluate), response());
    await removeRecentSticker(request({ id: HASH }, evaluate), response());
    expect(evaluate.mock.calls.map(c => c[1].action)).toEqual(['list', 'favorite', 'favorite-state', 'remove-recent']);
    const res = response();
    await setStickerFavorite(request({ favorite: 'yes', messageId: 'false_1@c.us_A' }, evaluate), res);
    expect(res.statusCode).toBe(400);
  });

  it('a dead page is a 503', async () => {
    const req = request({}, jest.fn());
    req.client.page.isClosed = () => true;
    const res = response();
    await listFavoriteStickers(req, res);
    expect(res.statusCode).toBe(503);
  });

  it('cleanDescriptor keeps the Lottie mimetype and drops everything unknown', () => {
    expect(cleanDescriptor({ ...sticker, mimetype: 'application/was' })?.mimetype).toBe('application/was');
    expect(cleanDescriptor({ ...sticker, mimetype: 'text/html' })?.mimetype).toBe('image/webp');
    expect(cleanDescriptor(null)).toBeNull();
  });
});

describe('a received sticker whose file left the server', () => {
  const body = { phone: '1@c.us', messageId: 'false_1203@g.us_ABC_5511@c.us' };
  // the page's calls in order: send, keep the key, ask the phone, send
  const page = (...answers: any[]) => {
    const evaluate = jest.fn();
    answers.forEach((a) => (a instanceof Error
      ? evaluate.mockRejectedValueOnce(a) : evaluate.mockResolvedValueOnce(a)));
    return evaluate;
  };
  const gone = (...soundPaths: string[]) => ({ fileGone: true, soundPaths });
  const get = axios.get as jest.Mock;

  beforeEach(() => get.mockReset());

  it('is asked for on the phone and sent once with the new link', async () => {
    const evaluate = page(gone(), true, { directPath: '/v/new', mediaKey: KEY, type: 'sticker' },
      { id: 'true_1@c.us_NEW' });
    const res = response();
    await sendStickerRoute(request(body, evaluate), res);
    expect([res.statusCode, res.body.response.id]).toEqual([200, 'true_1@c.us_NEW']);
    expect(evaluate.mock.calls[2][1].ids[0]).toBe(body.messageId);
    expect(evaluate.mock.calls[3][1]).toEqual({
      action: 'send', chatId: '1@c.us', messageId: body.messageId, soundPath: '', freshPath: '/v/new' });
  });

  it.each([[404], [410], [403]])('one at hand whose sound the server answers %p is not sent mute', async (status) => {
    get.mockResolvedValue({ status });
    const evaluate = page({ soundPaths: ['/v/s?oe=1'] });
    const res = response();
    await sendStickerRoute(request({ phone: '1@c.us', sticker }, evaluate), res);
    expect([res.statusCode, res.body.code]).toEqual([422, 'sticker_not_sendable']);
    expect(evaluate).toHaveBeenCalledTimes(1);
  });

  it.each([[{ status: 200 }], [{ status: 500 }], [new Error('no route from Node')]])(
    'one at hand is sent, once, when the server answers %p of its sound', async (answer) => {
      if (answer instanceof Error) get.mockRejectedValue(answer);
      else get.mockResolvedValue(answer);
      const evaluate = page({ soundPaths: ['/v/s?oe=1'] }, { id: 'X', withSound: true });
      const res = response();
      await sendStickerRoute(request(body, evaluate), res);
      expect([res.statusCode, res.body.response]).toEqual([200, { id: 'X', withSound: true }]);
      expect(evaluate.mock.calls.map((call) => call[1].soundPath)).toEqual([undefined, '/v/s?oe=1']);
    });

  // what the server answers of each address
  const server = (states: Record<string, number>) => get.mockImplementation(
    async (url: string) => ({ status: states[new URL(url).pathname] }));

  it.each([
    ['the live one of two', { '/v/old': 404, '/v/live': 200 }, false, '/v/live'],
    ['the known one rather than the unsure', { '/v/old': 500, '/v/live': 200 }, false, '/v/live'],
    ['the unsure one rather than none', { '/v/old': 404, '/v/live': 500 }, false, '/v/live'],
    ['none for a sticker that never had one', { '/v/old': 404, '/v/live': 410 }, true, ''],
  ])('the sound sent is %s', async (_name, states, mayBeMute, soundPath) => {
    server(states as any);
    const evaluate = page({ soundPaths: ['/v/old', '/v/live'], mayBeMute }, { id: 'X' });
    const res = response();
    await sendStickerRoute(request(body, evaluate), res);
    expect(res.statusCode).toBe(200);
    expect(evaluate.mock.calls[1][1].soundPath).toBe(soundPath);
  });

  it.each([
    [[{ soundPaths: ['/v/a'] }, { soundPaths: ['/v/b'] }]],
    [[gone(), true, { directPath: '/v/new' }, { soundPaths: ['/v/b'] }]],
  ])('a page that stops again is never told as sent', async (answers) => {
    get.mockResolvedValue({ status: 200 });
    const res = response();
    await sendStickerRoute(request(body, page(...answers)), res);
    expect([res.statusCode, res.body.code]).toEqual([503, 'sticker_send_failed']);
  });

  it('one at hand on the first look and gone on the second is asked of the phone', async () => {
    get.mockResolvedValue({ status: 200 });
    const evaluate = page({ soundPaths: ['/v/s'] }, gone('/v/s'), true, { directPath: '/v/new' }, { id: 'X' });
    const res = response();
    await sendStickerRoute(request(body, evaluate), res);
    expect(res.statusCode).toBe(200);
    expect(evaluate.mock.calls[4][1]).toMatchObject({ freshPath: '/v/new', soundPath: '/v/s' });
  });

  it.each([
    [{ reason: 'gone' }, 422, 'sticker_not_sendable'],
    [{ reason: 'not_found' }, 422, 'sticker_not_sendable'],
    // it may work later: the phone is off, or said nothing of the file
    [{ reason: 'no_answer' }, 503, 'sticker_send_failed'],
    [{ reason: 'failed' }, 503, 'sticker_send_failed'],
    [null, 503, 'sticker_send_failed'],
    [new Error('page error'), 503, 'sticker_send_failed'],
    [{ directPath: '.evil.example/x' }, 503, 'sticker_send_failed'],
  ])('is not sent when the phone answers %p', async (answer, status, code) => {
    const evaluate = page(gone(), true, answer);
    const res = response();
    await sendStickerRoute(request(body, evaluate), res);
    expect([res.statusCode, res.body.code]).toEqual([status, code]);
    expect(evaluate).toHaveBeenCalledTimes(3);
  });

  it.each([
    [{ status: 404 }, 422, 'sticker_not_sendable'],
    [{ status: 403 }, 422, 'sticker_not_sendable'],
    [{ status: 500 }, 503, 'sticker_send_failed'],
    [new Error('timeout'), 503, 'sticker_send_failed'],
  ])('with a sound the server answers %p is not sent mute, nor asked for', async (answer, status, code) => {
    if (answer instanceof Error) get.mockRejectedValue(answer);
    else get.mockResolvedValue(answer);
    const evaluate = page(gone('/v/s?oe=1'));
    const res = response();
    await sendStickerRoute(request(body, evaluate), res);
    expect([res.statusCode, res.body.code]).toEqual([status, code]);
    expect(evaluate).toHaveBeenCalledTimes(1);
  });

  it.each(['/v/s?oe=1', 'https://evil.example/v/s?oe=1', '//evil.example/v/s?oe=1'])(
    'with its sound still there (%p) is sent, WhatsApp’s own host asked', async (address) => {
      const destroy = jest.fn();
      get.mockResolvedValue({ status: 200, data: { destroy } });
      const evaluate = page(gone(address), true, { directPath: '/v/new' }, { id: 'X', withSound: true });
      const res = response();
      await sendStickerRoute(request(body, evaluate), res);
      expect(res.statusCode).toBe(200);
      expect(get.mock.calls[0][0]).toBe('https://mmg.whatsapp.net/v/s?oe=1');
      expect(destroy).toHaveBeenCalled();
    });

  it('is not sent when the client could have given up meanwhile', async () => {
    const now = jest.spyOn(Date, 'now');
    try {
      let clock = 0;
      now.mockImplementation(() => clock);
      const evaluate = page(gone(), true, { directPath: '/v/new' });
      const late = jest.fn((...args) => { clock += 30000; return evaluate(...args); });
      const res = response();
      await sendStickerRoute(request(body, late), res);
      expect([res.statusCode, res.body.code]).toEqual([503, 'sticker_send_failed']);
      expect(evaluate).toHaveBeenCalledTimes(3);
    } finally {
      now.mockRestore();
    }
  });

  it.each([
    [gone(), 422, 'sticker_not_sendable'],
    [new Error('Execution context was destroyed'), 503, 'sticker_unconfirmed'],
  ])('a second send that ends with %p is the end', async (error, status, code) => {
    const evaluate = page(gone(), true, { directPath: '/v/new' }, error);
    const res = response();
    await sendStickerRoute(request(body, evaluate), res);
    expect([res.statusCode, res.body.code]).toEqual([status, code]);
    expect(evaluate).toHaveBeenCalledTimes(4);
  });

  it.each(['sticker_not_sendable', 'sticker_unconfirmed', 'page error'])(
    'a send that ended with %p asks the phone for nothing', async (message) => {
      const evaluate = page(new Error(message));
      await sendStickerRoute(request(body, evaluate), response());
      expect(evaluate).toHaveBeenCalledTimes(1);
    });

  it('a favourite has no message to ask about', async () => {
    const evaluate = page(gone());
    const res = response();
    await sendStickerRoute(request({ phone: '1@c.us', sticker }, evaluate), res);
    expect([res.statusCode, res.body.code]).toEqual([422, 'sticker_not_sendable']);
    expect(evaluate).toHaveBeenCalledTimes(1);
  });
});

describe('sticker page runtime', () => {
  class FakeModel {
    [key: string]: any;
    mediaData: any;
    constructor(attrs: any) {
      Object.assign(this, attrs);
      this.mediaData = { set: (v: any) => Object.assign(this.mediaData, v) };
    }
    downloadMedia() { return Promise.resolve(); }
  }

  function install(extra: any = {}) {
    const favoriteSticker = new FakeModel({ id: HASH, filehash: HASH, mediaKey: KEY, directPath: '/v/f',
      stickerAudio: { directPath: '/v/s', mediaKey: KEY, size: 10 } });
    const favorites = { _hasInitializedFromCache: true, get: (id: string) => (id === HASH ? { sticker: favoriteSticker } : undefined),
      getModelsArray: () => [{ sticker: favoriteSticker }] };
    const recents = { _hasInitializedFromCache: false, get: () => undefined, getModelsArray: () => [] };
    const sendStickerToChat = jest.fn().mockResolvedValue({ messageSendResult: 'OK', msg: { id: { _serialized: 'true_1@c.us_NEW' } } });
    const restoreRecentStickers = jest.fn().mockResolvedValue(undefined);
    const modules: any = {
      WAWebStickerModel: { StickerModel: FakeModel },
      WAWebFavoriteStickerCollection: { FavoriteStickerCollection: favorites },
      WAWebFavoriteStickerAction: { addStickerMsgsToFavorites: jest.fn(), removeStickerMsgFromFavorites: jest.fn(),
        addStickerToFavorites: jest.fn(), removeStickerFromFavorites: jest.fn(), isStickerFilehashFavorited: () => true },
      WAWebRecentStickerCollectionMd: { RecentStickerCollectionMd: recents },
      WAWebRecentStickerAction: { removeStickerFromRecent: jest.fn() },
      WAWebStickerBridgeApi: { StickerBridgeApi: { restoreRecentStickers, restoreFavoriteStickers: jest.fn() } },
      WAWebSendStickerAction: { sendStickerToChat },
      ...extra,
    };
    (globalThis as any).WPP = {
      loader: { loadModule: (name: string) => modules[name] },
      chat: { find: jest.fn().mockResolvedValue({ id: '1@c.us' }),
        getMessageById: jest.fn().mockResolvedValue({ type: 'sticker', filehash: HASH, mediaKey: KEY, directPath: '/v/m' }) },
    };
    return { modules, sendStickerToChat, restoreRecentStickers };
  }

  afterEach(() => { delete (globalThis as any).WPP; });

  it('lists favourites as descriptors with their sound', async () => {
    install();
    const list = await stickersRuntime({ action: 'list', kind: 'favorites' });
    expect(list).toHaveLength(1);
    expect(list[0].filehash).toBe(HASH);
    expect(list[0].stickerAudio.directPath).toBe('/v/s');
  });

  it('loads the recent stickers from WhatsApp Web’s database before reading them', async () => {
    const { restoreRecentStickers } = install();
    expect(await stickersRuntime({ action: 'list', kind: 'recent' })).toEqual([]);
    expect(restoreRecentStickers).toHaveBeenCalled();
  });

  it('sends the favourite WhatsApp Web already holds, not a copy', async () => {
    const { sendStickerToChat } = install();
    const out = await stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us', sticker: { filehash: HASH } });
    expect(sendStickerToChat.mock.calls[0][1].directPath).toBe('/v/f');
    expect(out).toEqual({ id: 'true_1@c.us_NEW', withSound: true });
  });

  it('one with sound waits for the route to look at it, one without does not', async () => {
    const { sendStickerToChat } = install();
    const send = { action: 'send', chatId: '1@c.us' };
    expect(await stickersRuntime({ ...send, sticker: { filehash: HASH } }))
      .toEqual({ soundPaths: ['/v/s'], mayBeMute: true });
    expect(sendStickerToChat).not.toHaveBeenCalled();
    expect(await stickersRuntime({ ...send, sticker: { filehash: 'MUTE', mediaKey: KEY, directPath: '/v/m' } }))
      .toEqual({ id: 'true_1@c.us_NEW', withSound: false });
  });

  it('the copy WhatsApp Web holds and the one asked for can have different sounds', async () => {
    const { sendStickerToChat } = install();
    const live = { directPath: '/v/live', mediaKey: KEY, size: 10 };
    const send = { action: 'send', chatId: '1@c.us', sticker: { filehash: HASH, mediaKey: KEY,
      directPath: '/v/f', stickerAudio: live } };
    expect(await stickersRuntime(send)).toEqual({ soundPaths: ['/v/s', '/v/live'], mayBeMute: false });
    for (const soundPath of ['/v/live', '/v/s']) await stickersRuntime({ ...send, soundPath });
    expect(sendStickerToChat.mock.calls.map((call) => call[1].stickerAudio.directPath))
      .toEqual(['/v/live', '/v/s']);
    // the picture stays the held one's
    expect(sendStickerToChat.mock.calls[0][1].directPath).toBe('/v/f');
  });

  it('a held copy of another upload never brings its dead link back', async () => {
    const { sendStickerToChat, modules } = install();
    // one media object per file; the entry is of the upload that was downloaded
    const OTHER = HASH.replace('l7', 'x9');
    let entry: any = { directPath: '/v/dead', encFilehash: OTHER, mediaKey: 'OTHER' };
    const shared: any = { downloadStage: 'NEED_POKE', entries: { getDownloadEntry: () => entry } };
    const held = modules.WAWebFavoriteStickerCollection.FavoriteStickerCollection.get(HASH).sticker;
    Object.assign(held, { mediaObject: shared, directPath: '/v/dead', encFilehash: OTHER, mediaKey: 'OTHER',
      stickerAudio: { directPath: '/v/copy', mediaKey: KEY } });
    modules.WAWebStickerModel.StickerModel = class extends FakeModel {
      mediaObject = shared;
      async downloadMedia() {
        entry = { directPath: this.directPath, encFilehash: this.encFilehash, mediaKey: this.mediaKey };
        shared.downloadStage = 'RESOLVED';
      }
    };
    const send = { action: 'send', chatId: '1@c.us', sticker: { filehash: HASH, encFilehash: HASH,
      mediaKey: KEY, directPath: '/v/live', stickerAudio: { directPath: '/v/asked', mediaKey: KEY } } };
    const first = await stickersRuntime(send);
    expect(first).toEqual({ soundPaths: ['/v/asked', '/v/copy'], mayBeMute: false });
    for (const soundPath of first.soundPaths) await stickersRuntime({ ...send, soundPath });
    for (const [, model] of sendStickerToChat.mock.calls) {
      expect([model.directPath, model.encFilehash, model.mediaKey]).toEqual(['/v/live', HASH, KEY]);
    }
    expect(sendStickerToChat.mock.calls.map((call) => call[1].stickerAudio.directPath))
      .toEqual(['/v/asked', '/v/copy']);
  });

  it('an expired picture lists the held copy’s sound too', async () => {
    const { modules } = install();
    const held = modules.WAWebFavoriteStickerCollection.FavoriteStickerCollection.get(HASH).sticker;
    held.mediaObject = { downloadStage: 'NEED_POKE' };
    modules.WAWebStickerModel.StickerModel = class extends FakeModel {
      mediaObject = { downloadStage: 'NEED_POKE' };
    };
    const send = { action: 'send', chatId: '1@c.us', sticker: { filehash: HASH, mediaKey: KEY, directPath: '/v/x' } };
    expect(await stickersRuntime(send)).toEqual({ fileGone: true, soundPaths: [] });
    expect(await stickersRuntime({ ...send, sticker: { ...send.sticker,
      stickerAudio: { directPath: '/v/asked', mediaKey: KEY } } }))
      .toEqual({ fileGone: true, soundPaths: ['/v/asked', '/v/s'] });
  });

  it('a sound the sticker asked for never had is left out when it is gone', async () => {
    const { sendStickerToChat } = install();
    expect(await stickersRuntime({ action: 'send', chatId: '1@c.us', messageId: 'false_1@c.us_A',
      soundPath: '' })).toEqual({ id: 'true_1@c.us_NEW', withSound: false });
    expect(sendStickerToChat.mock.calls[0][1].stickerAudio).toBeUndefined();
  });

  it('builds a store sticker from its descriptor', async () => {
    const { sendStickerToChat } = install();
    await stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us',
      sticker: { filehash: 'OTHER', mediaKey: KEY, directPath: '/v/store', emojis: ['🥇'], isLottie: true } });
    const model = sendStickerToChat.mock.calls[0][1];
    expect(model.directPath).toBe('/v/store');
    expect(model.mediaData.isLottie).toBe(true);
    expect(model.mediaData.emojis).toEqual(['🥇']);
  });

  it('a held copy without a sound does not drop the descriptor’s sound', async () => {
    const { sendStickerToChat, modules } = install();
    const silent = new FakeModel({ id: HASH, filehash: HASH, mediaKey: KEY, directPath: '/v/r' });
    modules.WAWebRecentStickerCollectionMd.RecentStickerCollectionMd.get =
      (id: string) => (id === 'RECENT' ? { sticker: silent } : undefined);
    const out = await stickersRuntime({ action: 'send', soundPath: '/v/s2', chatId: '1@c.us', sticker: {
      filehash: 'RECENT', mediaKey: KEY, directPath: '/v/store',
      stickerAudio: { directPath: '/v/s2', mediaKey: KEY, size: 10 } } });
    const model = sendStickerToChat.mock.calls[0][1];
    expect(model).not.toBe(silent);
    expect(model.stickerAudio.directPath).toBe('/v/s2');
    expect(out.withSound).toBe(true);
  });

  it('a sticker whose file is gone from the server is not sent', async () => {
    const { sendStickerToChat, modules } = install();
    const gone = { filehash: 'OTHER', mediaKey: KEY, directPath: '/v/old' };
    modules.WAWebStickerModel.StickerModel = class extends FakeModel {
      mediaObject = { downloadStage: 'NEED_POKE' };
    };
    await expect(stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us', sticker: gone }))
      .resolves.toEqual({ fileGone: true, soundPaths: [] });
    await expect(stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us',
      sticker: { ...gone, stickerAudio: { directPath: '/v/s', mediaKey: KEY } } }))
      .resolves.toEqual({ fileGone: true, soundPaths: ['/v/s'] });
    expect(sendStickerToChat).not.toHaveBeenCalled();
  });

  it('the phone’s link clears the mark WhatsApp Web left on the file', async () => {
    const { sendStickerToChat, modules } = install();
    // as WhatsApp Web's: one media object per file, whatever the model
    const entry = { onServer: false, directPath: '/v/m', encFilehash: HASH, mediaKey: KEY,
      markWhetherOnServer(on: boolean) { this.onServer = on; } };
    const shared: any = { downloadStage: 'NEED_POKE', entries: {
      getDownloadEntry: () => entry,
      updateEntry: jest.fn((link: any) => { entry.directPath = link.directPath; return entry; }) } };
    modules.WAWebFavoriteStickerCollection.FavoriteStickerCollection.get = () => undefined;
    modules.WAWebStickerModel.StickerModel = class extends FakeModel {
      mediaObject = shared;
      async downloadMedia() { if (entry.onServer) shared.downloadStage = 'RESOLVED'; }
    };
    (globalThis as any).WPP.chat.getMessageById.mockResolvedValue({ type: 'sticker', filehash: HASH,
      encFilehash: HASH, mediaKey: KEY, directPath: '/v/m', deprecatedMms3Url: 'https://old.example/m' });
    const send = { action: 'send', soundPath: '/v/s', chatId: '1@c.us', messageId: 'false_1@c.us_A' };
    expect(await stickersRuntime(send)).toEqual({ fileGone: true, soundPaths: [] });
    expect(await stickersRuntime({ ...send, freshPath: '/v/new' })).toEqual({
      id: 'true_1@c.us_NEW', withSound: false });
    expect(entry.directPath).toBe('/v/new');
    expect(sendStickerToChat).toHaveBeenCalledTimes(1);
    expect(sendStickerToChat.mock.calls[0][1].directPath).toBe('/v/new');
    expect(sendStickerToChat.mock.calls[0][1].deprecatedMms3Url).toBeUndefined();
    // sent again, the file is at hand and the message still has the old link
    await stickersRuntime({ ...send, chatId: '2@c.us' });
    expect(sendStickerToChat.mock.calls[1][1].directPath).toBe('/v/new');
    expect(sendStickerToChat.mock.calls[1][1].deprecatedMms3Url).toBeUndefined();
    // another upload of the same picture has another key: its link is not taken
    entry.mediaKey = 'OTHER';
    await stickersRuntime({ ...send, chatId: '3@c.us' });
    expect(sendStickerToChat.mock.calls[2][1].directPath).toBe('/v/m');
  });

  it('a recent sticker takes its address from its media object', async () => {
    const { modules } = install();
    const recent = new FakeModel({ id: HASH, filehash: HASH, mimetype: 'image/webp',
      mediaObject: { entries: { getDownloadEntry: () => ({ directPath: '/v/e', mediaKey: KEY,
        encFilehash: HASH, mediaKeyTimestamp: 1700000000 }) } } });
    const recents = modules.WAWebRecentStickerCollectionMd.RecentStickerCollectionMd;
    recents._hasInitializedFromCache = true;
    recents.getModelsArray = () => [{ sticker: recent }];
    const [listed] = await stickersRuntime({ action: 'list', kind: 'recent' });
    expect(listed.directPath).toBe('/v/e');
    expect(listed.mediaKey).toBe(KEY);
    expect(listed.mediaKeyTimestamp).toBe(1700000000);
  });

  it('a Lottie favourite is known by its mimetype', async () => {
    const { modules } = install();
    const lottie = new FakeModel({ id: HASH, filehash: HASH, mediaKey: KEY, directPath: '/v/f',
      mimetype: 'application/was' });
    modules.WAWebFavoriteStickerCollection.FavoriteStickerCollection.getModelsArray = () => [{ sticker: lottie }];
    const [listed] = await stickersRuntime({ action: 'list', kind: 'favorites' });
    expect(listed.isLottie).toBe(true);
    expect(listed.isAnimated).toBe(true);
  });

  it('a refused send is an error, never a silent success', async () => {
    const { sendStickerToChat } = install();
    sendStickerToChat.mockResolvedValue({ messageSendResult: 'ERROR_CANCELLED' });
    await expect(stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us', sticker: { filehash: HASH } }))
      .rejects.toThrow('sticker_not_sendable');
  });

  it.each([
    [{ messageSendResult: 'ERROR_UPLOAD' }, 'sticker_send_failed'],
    [{ messageSendResult: 'ERROR_UNKNOWN' }, 'sticker_unconfirmed'],
    [undefined, 'sticker_unconfirmed'],
  ])('a send answered %p is told as %s', async (answer, code) => {
    const { sendStickerToChat } = install();
    sendStickerToChat.mockResolvedValue(answer);
    await expect(stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us', sticker: { filehash: HASH } }))
      .rejects.toThrow(code);
    sendStickerToChat.mockRejectedValue(new Error('page error'));
    await expect(stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us', sticker: { filehash: HASH } }))
      .rejects.toThrow('sticker_unconfirmed');
  });

  it('a held copy with a dead link gives way to the link asked for', async () => {
    const { sendStickerToChat, modules } = install();
    const held = modules.WAWebFavoriteStickerCollection.FavoriteStickerCollection.get(HASH).sticker;
    held.mediaObject = { downloadStage: 'NEED_POKE' };
    held.stickerAudio = undefined;
    await stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us', messageId: 'false_1@c.us_A' });
    expect(sendStickerToChat.mock.calls[0][1].directPath).toBe('/v/m');
  });

  it('a file that takes too long ends before anything is sent', async () => {
    jest.useFakeTimers();
    try {
      const { sendStickerToChat, modules } = install();
      modules.WAWebStickerModel.StickerModel = class extends FakeModel {
        downloadMedia() { return new Promise<void>(() => undefined); }
      };
      const sending = expect(stickersRuntime({ action: 'send', soundPath: '/v/s', chatId: '1@c.us',
        sticker: { filehash: 'OTHER', mediaKey: KEY, directPath: '/v/slow' } }))
        .rejects.toThrow('sticker_send_failed');
      await jest.advanceTimersByTimeAsync(30000);
      await sending;
      expect(sendStickerToChat).not.toHaveBeenCalled();
    } finally {
      jest.useRealTimers();
    }
  });

  it('a reply whose quote is not found is not sent without it', async () => {
    const { sendStickerToChat } = install();
    const chat = (globalThis as any).WPP.chat;
    const reply = { action: 'send', soundPath: '/v/s', chatId: '1@c.us', sticker: { filehash: HASH }, quotedMessageId: 'true_1@c.us_Q' };
    await stickersRuntime(reply);
    expect(sendStickerToChat.mock.calls[0][2].quotedMsg).toBeTruthy();
    chat.getMessageById.mockRejectedValue(Object.assign(new Error('none'), { code: 'msg_not_found' }));
    await expect(stickersRuntime(reply)).rejects.toThrow('quoted_message_not_found');
    chat.getMessageById.mockRejectedValue(new Error('page error'));
    await expect(stickersRuntime(reply)).rejects.toThrow('sticker_send_failed');
    expect(sendStickerToChat).toHaveBeenCalledTimes(1);
  });

  it('favourites a received sticker through WhatsApp Web’s own action', async () => {
    const { modules } = install();
    expect(await stickersRuntime({ action: 'favorite', favorite: true, messageId: 'false_1@c.us_A' }))
      .toEqual({ favorite: true });
    expect(modules.WAWebFavoriteStickerAction.addStickerMsgsToFavorites).toHaveBeenCalled();
    expect(await stickersRuntime({ action: 'favorite-state', messageId: 'false_1@c.us_A' }))
      .toEqual({ favorite: true });
  });

  it('a page without the sticker modules says so', async () => {
    install({ WAWebSendStickerAction: undefined });
    await expect(stickersRuntime({ action: 'list', kind: 'favorites' })).rejects.toThrow('stickers_unavailable');
  });
});
