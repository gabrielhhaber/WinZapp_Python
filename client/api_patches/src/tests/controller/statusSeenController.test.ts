import { sendStatusSeen, statusSeen } from '../../controller/statusSeenController';

const STATUS = '3EB0ABCDEF1234567890';
const AUTHOR = '5511911110001@c.us';

async function inPage(wpp: any, args: any) {
  const root = globalThis as any;
  const previous = root.WPP;
  root.WPP = wpp;
  try {
    return await sendStatusSeen(args);
  } finally {
    root.WPP = previous;
  }
}

test('the receipt goes to the poster with the status id', async () => {
  const send = jest.fn().mockResolvedValue(undefined);
  expect(await inPage({ status: { sendReadStatus: send } }, { author: AUTHOR, statusId: STATUS }))
    .toEqual({ ok: true });
  expect(send).toHaveBeenCalledWith(AUTHOR, `false_status@broadcast_${STATUS}_${AUTHOR}`);
});

test('a bad id or author is refused before anything is sent', async () => {
  const send = jest.fn();
  const wpp = { status: { sendReadStatus: send } };
  expect(await inPage(wpp, { author: AUTHOR, statusId: 'x' })).toEqual({ ok: false, code: 'invalid_request' });
  expect(await inPage(wpp, { author: 'nobody', statusId: STATUS })).toEqual({ ok: false, code: 'invalid_request' });
  expect(send).not.toHaveBeenCalled();
});

test('a build without the wrapper, or a failing send, is unavailable', async () => {
  expect(await inPage({ status: {} }, { author: AUTHOR, statusId: STATUS })).toEqual({ ok: false, code: 'unavailable' });
  const fail = jest.fn().mockRejectedValue(new Error('secret status text'));
  expect(await inPage({ status: { sendReadStatus: fail } }, { author: AUTHOR, statusId: STATUS }))
    .toEqual({ ok: false, code: 'unavailable' });
});

function response() {
  const res: any = {};
  res.status = jest.fn().mockReturnValue(res);
  res.json = jest.fn().mockReturnValue(res);
  return res;
}

test('the route answers success, or the failure code with no native error', async () => {
  const ok = response();
  await statusSeen({ params: { statusId: STATUS }, body: { author: AUTHOR },
    client: { page: { isClosed: () => false, evaluate: async () => ({ ok: true }) } } } as any, ok);
  expect(ok.status).toHaveBeenCalledWith(200);

  const bad = response();
  await statusSeen({ params: { statusId: STATUS }, body: {},
    client: { page: { isClosed: () => false, evaluate: async () => ({ ok: false, code: 'invalid_request' }) } } } as any, bad);
  expect(bad.status).toHaveBeenCalledWith(400);

  const down = response();
  await statusSeen({ params: { statusId: STATUS }, body: {}, client: { page: undefined } } as any, down);
  expect(down.status).toHaveBeenCalledWith(502);
  expect(down.json).toHaveBeenCalledWith({ status: 'error', code: 'unavailable' });
});
