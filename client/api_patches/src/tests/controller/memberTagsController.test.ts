import { memberTags, memberTagsInPage, setMemberTag, setMemberTagInPage } from '../../controller/memberTagsController';

const GROUP = '120363000000000001@g.us';
const wid = (id: string) => ({ toString: () => id });

function fakePage(options: { labels?: any; me?: string; myPhone?: string; member?: boolean; loaded?: boolean; chat?: any;
                             result?: any; missing?: string[] } = {}) {
  const chat = 'chat' in options ? options.chat : { id: wid(GROUP) };
  let loaded = options.loaded !== false;
  const send = jest.fn(async () => (options.result ?? { messageSendResult: 'OK' }));
  const load = jest.fn((_names: string[], done: () => void) => { loaded = true; done(); });
  (globalThis as any).WPP = { whatsapp: {
    WidFactory: { createWid: wid }, ChatStore: { get: () => chat },
    GroupMetadataStore: { get: () => ({ participants: { iAmMember: () => options.member !== false } }) },
    functions: { getPhoneNumber: (id: any) => (String(id) === '1@lid' ? wid('5511900000001@c.us') : undefined) },
  } };
  (globalThis as any).require = (name: string) => {
    if (options.missing?.includes(name)) throw new Error('no module');
    if (name === 'WAWebMemberLabelJob') return { getMemberLabelsForGroups: async () => options.labels };
    if (name === 'WAWebUserUtils') {
      return { getMeLidUserOrThrow: () => { if (!options.me) throw new Error('none'); return wid(options.me); },
        getMaybeMePnUser: () => (options.myPhone ? wid(options.myPhone) : null) };
    }
    if (name === 'WAWebMemberLabelCommonUtils') {
      return { isMemberLabelStrValid: (text: string) => text === '' || (text.length > 1 && text.length < 31) };
    }
    if (name === 'WAWebSendMemberLabelAction' && loaded) return { sendMemberLabelMsg: send };
    if (name === 'Bootloader') return { loadModules: load };
    throw new Error('no module');
  };
  return { send, load, chat };
}
const change = (tag: string) =>
  setMemberTagInPage({ groupId: GROUP, tag, loadTimeout: 20, sendTimeout: 20 });

describe('member tags', () => {
  const nodeRequire = (globalThis as any).require;
  afterEach(() => {
    delete (globalThis as any).WPP;
    (globalThis as any).require = nodeRequire;
  });

  it('reads the tags of the group, by @lid and by number, and says which is ours', async () => {
    fakePage({ me: '2@lid', labels: new Map([
      ['1@lid', { label: ' Teacher ' }], ['2@lid', { label: 'Student' }], ['3@lid', { label: '' }]]) });
    expect(await memberTagsInPage({ groupId: GROUP })).toEqual({ mine: 'Student', tags: [
      { id: '1@lid', phone: '5511900000001@c.us', tag: 'Teacher' }, { id: '2@lid', phone: '', tag: 'Student' }] });
  });

  it('knows our tag by the number when our @lid is not known', async () => {
    fakePage({ myPhone: '5511900000001@c.us', labels: new Map([
      ['1@lid', { label: 'Teacher' }], ['2@lid', { label: 'Student' }]]) });
    expect((await memberTagsInPage({ groupId: GROUP })).mine).toBe('Teacher');
  });

  it('finds who we are where an older WhatsApp Web kept it', async () => {
    fakePage({ me: '2@lid', labels: new Map([['2@lid', { label: 'Student' }]]) });
    const page = (globalThis as any).require;
    (globalThis as any).require = (name: string) =>
      name === 'WAWebUserUtils' ? {} : page(name === 'WAWebUserPrefsMeUser' ? 'WAWebUserUtils' : name);
    expect((await memberTagsInPage({ groupId: GROUP })).mine).toBe('Student');
  });

  it('answers no tags for a group that never had one, and unavailable without the module', async () => {
    fakePage();
    expect(await memberTagsInPage({ groupId: GROUP })).toEqual({ mine: '', tags: [] });
    fakePage({ missing: ['WAWebMemberLabelJob'] });
    expect(await memberTagsInPage({ groupId: GROUP })).toEqual({ error: 'unavailable' });
  });

  it('sends our tag, loading the sender only when the page has not', async () => {
    let page = fakePage();
    expect(await change('Teacher')).toEqual({ done: true });
    expect(page.send).toHaveBeenCalledWith(page.chat, 'Teacher');
    expect(page.load).not.toHaveBeenCalled();
    page = fakePage({ loaded: false });
    expect(await change('')).toEqual({ done: true });
    expect(page.load).toHaveBeenCalledTimes(1);
    expect(page.send).toHaveBeenCalledWith(page.chat, '');
  });

  it.each([
    [{}, 'x', 'invalid_tag'], [{ chat: undefined }, 'ok', 'group_unavailable'],
    [{ member: false }, 'ok', 'not_in_group'], [{ result: { messageSendResult: 'ERROR_UNKNOWN' } }, 'ok', 'refused'],
    [{ missing: ['WAWebMemberLabelCommonUtils'] }, 'ok', 'unavailable'],
    [{ loaded: false, missing: ['Bootloader'] }, 'ok', 'unavailable'],
  ])('says why nothing changed: %j %s', async (options, tag, code) => {
    fakePage(options as any);
    expect(await change(tag)).toEqual({ error: code });
  });

  it('does not call a send that takes too long refused', async () => {
    const { send } = fakePage();
    send.mockImplementation(() => new Promise(() => undefined));
    expect(await change('Teacher')).toEqual({ error: 'unconfirmed' });
  });

  it('answers the routes, trims the text and hides the group of a failure', async () => {
    const res: any = { status: jest.fn(() => res), json: jest.fn(() => res) };
    const error = jest.fn();
    const evaluate = jest.fn(async (): Promise<any> => ({ mine: '', tags: [] }));
    const req = (params: any, body?: any): any => ({ params, body, client: { page: { evaluate } }, logger: { error } });
    await memberTags(req({ groupId: '1@c.us' }), res);
    expect(res.status).toHaveBeenLastCalledWith(400);
    await setMemberTag(req({ groupId: GROUP }, {}), res);
    expect(res.json).toHaveBeenLastCalledWith({ status: 'error', code: 'invalid_tag' });
    expect(evaluate).not.toHaveBeenCalled();
    await memberTags(req({ groupId: GROUP }), res);
    expect(res.json).toHaveBeenLastCalledWith({ status: 'success', response: { mine: '', tags: [] } });
    evaluate.mockResolvedValue({ error: 'not_in_group' });
    await setMemberTag(req({ groupId: GROUP }, { tag: ' Teacher ' }), res);
    expect((evaluate.mock.calls as any).pop()[1]).toMatchObject({ groupId: GROUP, tag: 'Teacher' });
    expect(res.status).toHaveBeenLastCalledWith(403);
    evaluate.mockRejectedValue(new Error(GROUP));
    await memberTags(req({ groupId: GROUP }), res);
    expect(res.status).toHaveBeenLastCalledWith(500);
    expect(JSON.stringify([error.mock.calls, res.json.mock.calls.pop()])).not.toContain(GROUP);
  });
});
