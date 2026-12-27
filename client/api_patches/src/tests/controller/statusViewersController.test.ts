import { getStatusViewers, statusViewers } from '../../controller/statusViewersController';

const STATUS = '3EB0ABCDEF1234567890';
const own = { id: { id: STATUS, fromMe: true } };
const theirs = { id: { id: 'OTHER1234567', fromMe: false } };
const INFO = {
  read: [
    { id: '5511911110001@c.us', t: 1700000001 },
    { id: { toString: () => '5511911110002@lid' }, t: 1700000002 },
  ],
};

function page({ query = jest.fn().mockResolvedValue(INFO), loaded = true, mine = true,
                myStatus = { getAllMsgs: () => [theirs, own], noEarlierMsgs: true } }: any = {}) {
  let available = loaded;
  const bootloader = { loadModules: jest.fn((_names: string[], done: () => void) => { available = true; done(); }) };
  const apiMessageInfoStore = {};
  Object.defineProperty(apiMessageInfoStore, 'queryMsgInfo', { get: () => (available ? query : undefined) });
  return {
    query, bootloader, myStatus,
    WPP: { status: { getMyStatus: jest.fn().mockResolvedValue(mine ? myStatus : null) } },
    require: (name: string) => {
      if (name === 'Bootloader') return bootloader;
      if (name === 'WAWebApiMessageInfoStore') return apiMessageInfoStore;
      return undefined;
    },
  };
}

async function inPage(fake: any, statusId: string) {
  const root = globalThis as any;
  const previous = { WPP: root.WPP, require: root.require };
  root.WPP = fake.WPP;
  root.require = fake.require;
  try {
    return await getStatusViewers({ statusId });
  } finally {
    root.WPP = previous.WPP;
    root.require = previous.require;
  }
}

test('the viewers of the account\'s own status are returned with when', async () => {
  const fake = page();
  expect(await inPage(fake, STATUS)).toEqual({
    ok: true,
    viewers: [
      { jid: '5511911110001@c.us', t: 1700000001 },
      { jid: '5511911110002@lid', t: 1700000002 },
    ],
  });
  expect(fake.query).toHaveBeenCalledWith(own.id);
  expect(fake.bootloader.loadModules).not.toHaveBeenCalled();
});

test('the message-info module is loaded when nobody opened it yet', async () => {
  const fake = page({ loaded: false });
  expect(await inPage(fake, STATUS)).toEqual({ ok: true, viewers: expect.any(Array) });
  expect(fake.bootloader.loadModules.mock.calls[0][0]).toEqual(['WAWebApiMessageInfoStore']);
});

test('a page that still has no such store after loading is "unavailable"', async () => {
  const fake = page({ loaded: false });
  fake.bootloader.loadModules.mockImplementation((_names: string[], done: () => void) => done());
  expect(await inPage(fake, STATUS)).toEqual({ ok: false, code: 'unavailable' });
});

test('an entry that names nobody is left out', async () => {
  const fake = page({ query: jest.fn().mockResolvedValue({ read: [{ t: 1700000001 }, ...INFO.read] }) });
  expect((await inPage(fake, STATUS)).viewers).toHaveLength(2);
});

test.each([
  ['a status of someone else', 'OTHER1234567', 'not_found'],
  ['an id this account never posted', 'MISSING12345', 'not_found'],
  ['something that is not an id', '../etc', 'invalid_request'],
])('%s never queries viewers', async (_name, id, code) => {
  const fake = page();
  expect(await inPage(fake, id)).toEqual({ ok: false, code });
  expect(fake.query).not.toHaveBeenCalled();
});

test('statuses WhatsApp Web has not loaded yet are "unavailable", never "not found"', async () => {
  expect(await inPage(page({ mine: false }), STATUS)).toEqual({ ok: false, code: 'unavailable' });
});

test('a failed query is "unavailable", with no native text', async () => {
  const fake = page({ query: jest.fn().mockRejectedValue(new Error('private status text')) });
  const result = await inPage(fake, STATUS);
  expect(result).toEqual({ ok: false, code: 'unavailable' });
  expect(JSON.stringify(result)).not.toMatch(/private/);
});

test('a status nobody saw is an empty viewer list, not a failure', async () => {
  const fake = page({ query: jest.fn().mockResolvedValue({ read: [], delivery: [] }) });
  expect(await inPage(fake, STATUS)).toEqual({ ok: true, viewers: [] });
});

test.each([
  ['no list', {}],
  ['another name for it', { reads: [] }],
  ['nothing', undefined],
])('an answer with %s is "unavailable", never "nobody saw it"', async (_name, answer) => {
  const fake = page({ query: jest.fn().mockResolvedValue(answer) });
  expect(await inPage(fake, STATUS)).toEqual({ ok: false, code: 'unavailable' });
});

function response() {
  const res: any = { statusCode: 0, body: null };
  res.status = (code: number) => { res.statusCode = code; return res; };
  res.json = (body: unknown) => { res.body = body; return res; };
  return res;
}

test.each([
  [{ ok: true, viewers: [{ jid: '5511911110001@c.us', t: 1 }] }, 200,
   { status: 'success', response: [{ jid: '5511911110001@c.us', t: 1 }] }],
  [{ ok: false, code: 'not_found' }, 404, { status: 'error', code: 'not_found' }],
  [{ ok: false, code: 'unavailable' }, 502, { status: 'error', code: 'unavailable' }],
])('the route answers %o as HTTP %i', async (result, status, body) => {
  const evaluate = jest.fn().mockResolvedValue(result);
  const res = response();
  await statusViewers(
    { params: { statusId: STATUS }, client: { page: { isClosed: () => false, evaluate } } } as any,
    res,
  );
  expect(evaluate).toHaveBeenCalledWith(getStatusViewers, { statusId: STATUS });
  expect(res.statusCode).toBe(status);
  expect(res.body).toEqual(body);
});
