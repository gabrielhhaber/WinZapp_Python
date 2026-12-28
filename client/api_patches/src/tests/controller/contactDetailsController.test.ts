import { contactDetails, contactDetailsInPage } from '../../controller/contactDetailsController';

const PHONE = '5511900000001@c.us';
const LID = '99900000001@lid';
const wid = (id: string) => ({ toString: () => id, isLid: () => id.endsWith('@lid') });
const PRIVACY = { FB: 'FB', BSP: 'BSP', E2EE: 'E2EE' };

function fakePage(options: { contacts?: Record<string, any>; chats?: Record<string, any>; profile?: any } = {}) {
  const get = (rows?: Record<string, any>) => ({ get: (id: any) => rows?.[String(id)] });
  const fetchBizProfile = jest.fn(async () => {
    if (options.profile instanceof Error) throw options.profile;
    return options.profile;
  });
  (globalThis as any).WPP = { whatsapp: {
    WidFactory: { createWid: wid }, ContactStore: get(options.contacts), ChatStore: get(options.chats),
    BusinessProfileStore: { fetchBizProfile },
    functions: { getCurrentLid: () => wid(LID), getPhoneNumber: () => wid(PHONE) },
  } };
  (globalThis as any).require = (name: string) => {
    if (name !== 'WAWebPrivacyModeSystemMsg') throw new Error('no module');
    return { ReducedPrivacyMode: PRIVACY, getReducedPrivacyMode: (mode: any) => mode.kind };
  };
  return fetchBizProfile;
}
const read = (contactId = PHONE) => contactDetailsInPage({ contactId, timeout: 20 });

describe('contact details', () => {
  const nodeRequire = (globalThis as any).require;
  afterEach(() => {
    delete (globalThis as any).WPP;
    (globalThis as any).require = nodeRequire;
  });

  it('reads a person from whichever of the two contacts has the field', async () => {
    const asked = fakePage({ contacts: { [PHONE]: { username: '' }, [LID]: { username: 'some.one' } },
                             chats: { [LID]: { limitSharing: { sharingLimited: true } } } });
    expect(await read('5511900000001@s.whatsapp.net')).toEqual({
      username: 'some.one', verified: false, managedBy: null, advancedPrivacy: true, business: null });
    expect(asked).not.toHaveBeenCalled();
  });

  it('gives the business profile in plain values', async () => {
    fakePage({ contacts: { [LID]: { id: wid(LID), isBusiness: true, verifiedLevel: 2 } }, profile: {
      categories: [{ id: '1', localized_display_name: 'Bakery' }], description: ' Bread ', address: null,
      email: 'a@b.c', website: [{ url: 'https://a.b' }, {}], memberSinceText: 'Joined in March, 2019',
      businessHours: { config: { mon: { mode: 'specific_hours', hours: [[540, 1080], [1]] }, tue: { mode: 'open_24h' } } } } });
    const answer = await read(LID);
    expect(answer.verified).toBe(true);
    expect(answer.business).toEqual({ categories: ['Bakery'], description: 'Bread', address: '', email: 'a@b.c',
      websites: ['https://a.b'], memberSince: 'Joined in March, 2019', hours: [
        { day: 'mon', mode: 'specific_hours', ranges: [[540, 1080]] }, { day: 'tue', mode: 'open_24h', ranges: [] }] });
  });

  it.each([[{ isHosted: true }, 'meta'], [{ privacyMode: { kind: 'FB' } }, 'meta'],
    [{ privacyMode: { kind: 'BSP' } }, 'partner'], [{ privacyMode: { kind: 'E2EE' } }, null], [{}, null]])(
    'says who manages the chat: %j', async (contact, expected) => {
      fakePage({ contacts: { [PHONE]: contact } });
      expect((await read()).managedBy).toBe(expected);
    });

  it('answers the rest when the business profile fails or never comes', async () => {
    const contacts = { [PHONE]: { id: wid(PHONE), isBusiness: true, username: 'shop' } };
    fakePage({ contacts, profile: new Error('x') });
    expect(await read()).toMatchObject({ username: 'shop', business: null });
    fakePage({ contacts }).mockImplementation(() => new Promise(() => undefined));
    expect(await read()).toMatchObject({ username: 'shop', business: null });
  });

  it('tells a group its advanced privacy, and null for a chat it has not', async () => {
    fakePage({ chats: { '1-2@g.us': { acp2Setting: { enabled: true } }, '3@g.us': {} } });
    expect(await read('1-2@g.us')).toMatchObject({ advancedPrivacy: true, business: null });
    expect((await read('3@g.us')).advancedPrivacy).toBe(false);
    expect((await read('4@g.us')).advancedPrivacy).toBeNull();
  });

  it('refuses what is not a chat of these and hides the id of a failure', async () => {
    const res: any = { status: jest.fn(() => res), json: jest.fn(() => res) };
    await contactDetails({ params: { contactId: '1@newsletter' } } as any, res);
    expect(res.status).toHaveBeenLastCalledWith(400);
    const error = jest.fn();
    await contactDetails({ params: { contactId: PHONE }, logger: { error },
      client: { page: { evaluate: async () => { throw new Error(PHONE); } } } } as any, res);
    expect(res.status).toHaveBeenLastCalledWith(500);
    expect(JSON.stringify([error.mock.calls, res.json.mock.calls])).not.toContain('5511900000001');
  });
});
