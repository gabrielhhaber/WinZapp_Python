// A media is only ever downloaded from WhatsApp's servers: the fields with the
// address were written by who sent the message.
const get = jest.fn();
jest.mock('axios', () => {
  const axios: any = { get: (...args: any[]) => get(...args) };
  return { __esModule: true, ...axios, default: axios };
});
jest.mock('../../util/mediaReupload', () => ({ recoverMediaFromPhone: async () => ({ reason: 'failed' }) }));
jest.mock('../../services/messageResolver', () => ({ resolveMessageForMedia: jest.fn() }));

import { download, downloadMediaByMessage, getMediaByMessage } from '../../controller/sessionController';
import { resolveMessageForMedia } from '../../services/messageResolver';
import { autoDownload } from '../../util/functions';
import { mediaAddress, onWhatsappHost, withMediaAddress } from '../../util/mediaAddress';

const MMG = 'https://mmg.whatsapp.net';

describe('mediaAddress', () => {
  it.each([
    ['its own address', { clientUrl: `${MMG}/v/t62?ccb=1&oh=x%3D` }, `${MMG}/v/t62?ccb=1&oh=x%3D`],
    ['another server of WhatsApp', { deprecatedMms3Url: ' https://media.fgru5-1.fna.whatsapp.net/v/a ' },
      'https://media.fgru5-1.fna.whatsapp.net/v/a'],
    ['the field a stored message has', { url: `${MMG}/v/b` }, `${MMG}/v/b`],
    ['a directPath alone', { directPath: '/v/c?x=1' }, `${MMG}/v/c?x=1`],
    ['a directPath without its slash', { directPath: 'v/c' }, `${MMG}/v/c`],
    ['the good one of two', { clientUrl: 'https://evil.example/a', deprecatedMms3Url: `${MMG}/v/d` }, `${MMG}/v/d`],
    ['the renewed path before the dead link of a re-uploaded media',
      { deprecatedMms3Url: `${MMG}/v/dead`, directPath: '/v/new?x=1' }, `${MMG}/v/new?x=1`],
    ['the address it was given before both',
      { clientUrl: `${MMG}/v/given`, deprecatedMms3Url: `${MMG}/v/dead`, directPath: '/v/new' }, `${MMG}/v/given`],
    ['the directPath before a foreign path', { clientUrl: 'https://evil.example/a', directPath: '/v/e' }, `${MMG}/v/e`],
    ['nothing', {}, ''],
    ['no message', null, ''],
  ])('%s', (_name, media, expected) => {
    expect(mediaAddress(media)).toBe(expected);
  });

  it.each([
    'https://evil.example/v/a?x=1',
    'http://mmg.whatsapp.net/v/a',
    'https://mmg.whatsapp.net@evil.example/v/a',
    'https://mmg.whatsapp.net:8443/v/a',
    'https://mmg.whatsapp.net.evil.example/v/a',
    'https://evilwhatsapp.net/v/a',
    'https://evil.example\\@mmg.whatsapp.net/v/a',
    '//evil.example/v/a',
    '@evil.example/v/a',
    '.evil.example/v/a',
    'http://127.0.0.1:6300/api',
    'file:///c:/x',
  ])('never leaves WhatsApp: %s', address => {
    for (const field of ['clientUrl', 'url', 'deprecatedMms3Url', 'directPath']) {
      const result = new URL(mediaAddress({ [field]: address }));
      expect([result.protocol, result.host, result.username]).toEqual(['https:', 'mmg.whatsapp.net', '']);
    }
  });

  it.each(['data:text/plain,a', 'javascript:a', 'https://', '', undefined])('has no path to ask: %p', address => {
    expect(onWhatsappHost(address)).toBe('');
  });

  it('leaves a message without any address as it was', () => {
    expect(withMediaAddress({ id: 'M' })).toEqual({ id: 'M' });
  });
});

describe('every download of a message asks WhatsApp only', () => {
  const foreign = () => ({ id: 'true_1@c.us_M', mediaKey: 'S0tL', type: 'image', mimetype: 'image/jpeg',
    clientUrl: 'https://evil.example/v/a', deprecatedMms3Url: 'https://evil.example/v/a' });
  const logger = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
  let asked: string[];
  let client: any;

  beforeEach(() => {
    asked = [];
    get.mockReset().mockImplementation(async (address: string) => {
      asked.push(address);
      throw new Error('refused');
    });
    client = {
      page: { isClosed: () => false, evaluate: jest.fn().mockResolvedValue(null) },
      downloadMedia: jest.fn().mockResolvedValue(null),
      getMessageById: jest.fn(async () => foreign()),
      // reads the same two fields, in the same order, as the library's
      decryptFile: jest.fn(async (m: any) => {
        asked.push(m.clientUrl || m.deprecatedMms3Url);
        throw new Error('refused');
      }),
    };
  });

  async function route(handler: any, body: any = {}) {
    const res: any = { headersSent: false, status: () => res, json: () => res };
    await handler({ client, logger, headers: {}, params: { messageId: 'M' }, body, session: 's' } as any, res);
  }

  afterEach(() => {
    expect(asked.length).toBeGreaterThan(0);
    expect(asked.filter((address) => !address.startsWith(`${MMG}/`))).toEqual([]);
  });

  it('get-media-by-message, for the message found and for the fresh one', async () => {
    (resolveMessageForMedia as jest.Mock).mockResolvedValue(foreign());
    await route(getMediaByMessage);
    expect(client.getMessageById).toHaveBeenCalled();
    expect(asked).toHaveLength(4); // each one with progress, then by the library
  });

  it('get-media-by-message with the address in the request', async () => {
    client.getMessageById.mockResolvedValue(null);
    await route(getMediaByMessage, { ...foreign(), clientUrl: undefined, url: 'https://evil.example/v/a' });
  });

  it('download-media', async () => {
    client.getMessageById.mockResolvedValue(foreign());
    await route(downloadMediaByMessage, { messageId: 'M' });
  });

  it('the download to a file', async () => {
    await download(foreign(), client, logger).catch(() => null);
  });

  it('the automatic download', async () => {
    await autoDownload(client, { serverOptions: { webhook: {} }, logger }, foreign()).catch(() => null);
  });
});
