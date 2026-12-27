import {
  reportContact, reportContactInPage, securityCode, securityCodeInPage,
} from '../../controller/contactSafetyController';

const PHONE = '5511900000001@c.us';
const LID = '99900000001@lid';
const CODE = '1'.repeat(60);
const wid = (id: string) => ({ toString: () => id, isLid: () => id.endsWith('@lid') });
const nodeRequire = (globalThis as any).require;

function fakePage(modules: Record<string, any>, chats: Record<string, any> = {}) {
  (globalThis as any).WPP = { whatsapp: {
    WidFactory: { createWid: wid }, ChatStore: { get: (id: any) => chats[String(id)] },
    functions: { getCurrentLid: () => wid(LID), getPhoneNumber: () => wid(PHONE) },
  } };
  (globalThis as any).require = (name: string) => {
    if (!modules[name]) throw new Error('no module');
    return modules[name];
  };
}

afterEach(() => {
  delete (globalThis as any).WPP;
  (globalThis as any).require = nodeRequire;
});

describe('security code', () => {
  const answering = (data: any) => {
    const getIdentityVerificationData = jest.fn(async (_request: any) => data);
    fakePage({ WAWebIdentityVerificationApi: { getIdentityVerificationData } });
    return getIdentityVerificationData;
  };

  it.each(['5511900000001@s.whatsapp.net', LID])('asks with both addresses of %s', async (contactId) => {
    const asked = answering({ numericCodeV3: null, numericCodeV4: '11111 '.repeat(12) });
    expect(await securityCodeInPage({ contactId })).toEqual({ code: CODE, alternate: '' });
    const { jid, lid, ...rest } = asked.mock.calls[0][0];
    expect([String(jid), String(lid), rest]).toEqual([PHONE, LID, { isRemoteGuest: false, shareOwnPn: true }]);
  });

  it('gives the older code alone or beside the new one', async () => {
    answering({ numericCodeV3: '2', numericCodeV4: '1' });
    expect(await securityCodeInPage({ contactId: PHONE })).toEqual({ code: '1', alternate: '2' });
    answering({ numericCodeV3: '2', numericCodeV4: null });
    expect(await securityCodeInPage({ contactId: PHONE })).toEqual({ code: '2', alternate: '' });
  });

  it('fetches the drawer that brings the code when the page does not have it yet', async () => {
    const api = { getIdentityVerificationData: jest.fn(async () => ({ numericCodeV4: '1' })) };
    const modules: Record<string, any> = {
      Bootloader: { loadModules: jest.fn((_names: string[], done: () => void) => {
        modules.WAWebIdentityVerificationApi = api;
        done();
      }) },
    };
    fakePage(modules);
    expect(await securityCodeInPage({ contactId: PHONE })).toEqual({ code: '1', alternate: '' });
    expect(await securityCodeInPage({ contactId: PHONE })).toEqual({ code: '1', alternate: '' });
    expect(modules.Bootloader.loadModules.mock.calls.map((call: any[]) => call[0]))
      .toEqual([['WAWebVerificationDrawer.react']]);
  });

  it('says when there is no code yet and when the page has no such function', async () => {
    answering(null);
    expect(await securityCodeInPage({ contactId: PHONE })).toEqual({ error: 'no_keys' });
    fakePage({});
    expect(await securityCodeInPage({ contactId: PHONE })).toEqual({ error: 'unavailable' });
  });
});

describe('report a contact', () => {
  const answering = (answer: any, chats: Record<string, any>) => {
    const reportSpam = jest.fn(async (..._args: any[]) => answer);
    fakePage({ WAWebReportSpamJob: { reportSpam },
               WAWebSpamConstants: { SpamFlow: { AccountInfoReport: 'account_info_report' } } }, chats);
    return reportSpam;
  };

  it('reports the chat found by either address, from the contact information', async () => {
    const chat = { id: LID };
    const reported = answering({ reportIdMixin: { reportId: 'x' } }, { [LID]: chat });
    expect(await reportContactInPage({ contactId: PHONE })).toEqual({ reported: true });
    expect(reported.mock.calls).toEqual([[chat, 'account_info_report']]);
  });

  it('tells a refusal, a missing chat and a page without the function', async () => {
    answering({ errorCode: 429, errorText: 'x' }, { [PHONE]: {} });
    expect(await reportContactInPage({ contactId: PHONE })).toEqual({ error: 'report_failed' });
    const reported = answering({}, {});
    expect(await reportContactInPage({ contactId: PHONE })).toEqual({ error: 'no_chat' });
    expect(reported).not.toHaveBeenCalled();
    fakePage({});
    expect(await reportContactInPage({ contactId: PHONE })).toEqual({ error: 'unavailable' });
  });
});

describe('the two routes', () => {
  const call = async (route: any, contactId: any, evaluate: any) => {
    const res: any = { status: jest.fn(() => res), json: jest.fn(() => res) };
    const error = jest.fn();
    await route({ params: { contactId }, body: { contactId }, logger: { error }, client: { page: { evaluate } } }, res);
    return { status: res.status.mock.calls[0][0], body: res.json.mock.calls[0][0], logged: error.mock.calls };
  };

  it.each([securityCode, reportContact])('refuse a group and hide the id of a failure', async (route) => {
    const evaluate = jest.fn(async () => { throw new Error(PHONE); });
    expect((await call(route, '1-2@g.us', evaluate)).status).toBe(400);
    expect((await call(route, undefined, evaluate)).status).toBe(400);
    expect(evaluate).not.toHaveBeenCalled();
    const failed = await call(route, PHONE, evaluate);
    expect(failed.status).toBe(500);
    expect(JSON.stringify(failed)).not.toContain('5511900000001');
  });

  it('give the answer, or the status of what went wrong', async () => {
    expect(await call(securityCode, PHONE, async () => ({ code: CODE, alternate: '' }))).toMatchObject({
      status: 200, body: { status: 'success', response: { code: CODE, alternate: '' } } });
    for (const [error, status] of [['no_keys', 409], ['unavailable', 503], ['no_chat', 404], ['report_failed', 502]]) {
      expect((await call(reportContact, PHONE, async () => ({ error }))).status).toBe(status);
    }
  });
});
