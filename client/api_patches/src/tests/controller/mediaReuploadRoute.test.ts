// The route that serves a message's file asks the phone as its last step, and
// says why with the codes client/core/media_failure.py words.
const recover = jest.fn();
const resolveMessage = jest.fn();
jest.mock('../../util/mediaReupload', () => ({
  recoverMediaFromPhone: (...args: any[]) => recover(...args),
}));
jest.mock('../../services/messageResolver', () => ({
  resolveMessageForMedia: (...args: any[]) => resolveMessage(...args),
}));

import { getMediaByMessage } from '../../controller/sessionController';

const ID = 'true_1@g.us_M_2@lid';

async function run(answer: unknown, link = 'https://mmg.whatsapp.net/v/old') {
  recover.mockReset().mockResolvedValue(answer);
  resolveMessage.mockReset().mockResolvedValue({
    id: ID, mediaKey: 'K', mimetype: 'audio/ogg', type: 'ptt',
    clientUrl: link });
  const gone = jest.fn().mockRejectedValue(new Error('404'));
  const client: any = {
    page: { isClosed: () => false, evaluate: jest.fn().mockResolvedValue(null) },
    decryptFile: gone, downloadMedia: jest.fn().mockResolvedValue(null), getMessageById: jest.fn().mockResolvedValue(null),
  };
  const logger = { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() };
  const res: any = { statusCode: 200, body: null, headersSent: false };
  res.status = (code: number) => { res.statusCode = code; return res; };
  res.json = (body: unknown) => { res.body = body; return res; };
  const req: any = { client, logger, headers: {}, params: { messageId: ID }, session: 's',
    body: {} };
  await getMediaByMessage(req, res);
  return res;
}

describe('getMediaByMessage, file gone from the server', () => {
  it.each(['https://mmg.whatsapp.net/v/old', ''])('serves what the phone uploaded again (link %p)', async link => {
    const res = await run({ buffer: Buffer.from('hi') }, link);
    // the whole id: a group message is not found without its participant
    expect(recover).toHaveBeenCalledWith(expect.anything(), ID, expect.objectContaining({ mediaKey: 'K' }), expect.anything(),
      expect.any(Number)); // how long the client has been waiting already
    expect([res.statusCode, res.body]).toEqual([200, { base64: 'aGk=', mimetype: 'audio/ogg' }]);
  });

  it.each([
    ['gone', 410, 'media_gone_from_phone'],
    ['no_answer', 504, 'media_retry_no_answer'],
    ['unreadable', 502, 'media_retry_unreadable'],
    ['failed', 500, undefined],
    ['not_found', 500, undefined],
  ])('says why it could not: %s', async (reason, status, code) => {
    const res = await run({ reason });
    expect([res.statusCode, res.body.code]).toEqual([status, code]);
  });
});
