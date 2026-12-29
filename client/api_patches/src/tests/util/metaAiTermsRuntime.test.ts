import { metaAiTermsInPage } from '../../util/metaAiTermsRuntime';

const ID = '20250502';
const wap = (tag: string, attrs: any = null, content?: any) => ({
  tag,
  attrs: attrs || {},
  content,
});

type Server = {
  accepted?: boolean;
  refuse?: string; // result code the server answers with an error
  silent?: boolean; // the get query is never answered
  local?: string;
};

function page(server: Server) {
  const sent: any[] = [];
  const root = globalThis as any;
  root.window = root;
  root.WPP = {
    loader: {
      moduleRequire: (name: string) =>
        name === 'WAWebBotGating'
          ? { getMasterBotNoticeId: () => ID }
          : { TosManager: { getState: () => server.local || 'UNKNOWN' } },
    },
    whatsapp: {
      websocket: {
        wap,
        generateId: () => `id-${sent.length}`,
        sendSmaxStanza: async (stanza: any) => {
          sent.push(stanza);
          const child = stanza.content[0];
          if (stanza.attrs.type === 'set') {
            if (child.attrs.result === server.refuse) {
              return wap('iq', { type: 'error' }, [
                wap('error', { code: '406' }),
              ]);
            }
            if (child.attrs.result === '5') server.accepted = true;
            return wap('iq', { type: 'result' });
          }
          if (server.silent) return new Promise(() => {});
          const attrs = server.accepted
            ? { id: ID }
            : { id: ID, state: 'false' };
          return wap('iq', { type: 'result' }, [
            wap('tos', null, [wap('notice', attrs)]),
          ]);
        },
      },
    },
  };
  return sent;
}

const run = (accept: boolean) =>
  metaAiTermsInPage({
    accept,
    fallbackId: 'other',
    timeoutMs: 20,
    rereadMs: 1,
  });

const results = (sent: any[]) =>
  sent
    .filter((s) => s.attrs.type === 'set')
    .map((s) => s.content[0].attrs.result);

afterEach(() => {
  delete (globalThis as any).WPP;
  delete (globalThis as any).window;
});

test('reads the notice from WhatsApp, whatever WhatsApp Web remembers', async () => {
  const sent = page({ local: 'ACCEPTED' });
  expect(await run(false)).toEqual({ noticeId: ID, state: 'NOT_ACCEPTED' });
  expect(sent[0].attrs).toMatchObject({
    to: 's.whatsapp.net',
    type: 'get',
    xmlns: 'tos',
  });
  expect(sent[0].content[0].content[0].attrs).toEqual({ id: ID });
});

test('falls back to the local state only when the query is not answered', async () => {
  page({ silent: true, local: 'NOT_ACCEPTED' });
  expect((await run(false)).state).toBe('NOT_ACCEPTED');
  page({ silent: true });
  expect((await run(false)).state).toBe('UNKNOWN');
});

test('accepting sends shown and accepted, then reads back', async () => {
  const sent = page({});
  expect(await run(true)).toEqual({ noticeId: ID, state: 'ACCEPTED' });
  expect(results(sent)).toEqual(['105', '5']);
});

test('nothing is sent for an account that already accepted', async () => {
  const sent = page({ accepted: true });
  expect((await run(true)).state).toBe('ACCEPTED');
  expect(results(sent)).toEqual([]);
});

test('a refused "shown" mark does not stop the acceptance', async () => {
  page({ refuse: '105' });
  expect((await run(true)).state).toBe('ACCEPTED');
});

test('a refused acceptance is not a success', async () => {
  page({ refuse: '5' });
  expect(await run(true)).toEqual({
    noticeId: ID,
    state: 'UNKNOWN',
    error: 'accept-refused',
    failures: ['accept: refused 406'],
  });
});

test('an acceptance that cannot be read back is not a success', async () => {
  page({ silent: true });
  const result = await run(true);
  expect(result.state).toBe('UNKNOWN');
  expect(result.failures).toContain('read: timeout');
});
