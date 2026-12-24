import {
  removeContact,
  saveContact,
  toWid,
} from '../../controller/contactSaveController';

function mockRes() {
  const res: any = { statusCode: 0, body: null };
  res.status = (code: number) => {
    res.statusCode = code;
    return res;
  };
  res.json = (payload: any) => {
    res.body = payload;
    return res;
  };
  return res;
}

/**
 * A page that really runs the in-page function, against a fake WPP put on a
 * global `window`. What WPP.contact.* does is the test's to decide.
 */
function pageRunning(contact: any, whatsapp?: any) {
  return {
    isClosed: () => false,
    evaluate: async (fn: any, arg: unknown) => {
      (globalThis as any).window = { WPP: { contact, whatsapp } };
      try {
        return await fn(arg);
      } finally {
        delete (globalThis as any).window;
      }
    },
  };
}

/**
 * What WhatsApp Web's own save needs of the page; `phoneOf` is the number it
 * knows for an @lid.
 */
function nativeSave(phoneOf?: string) {
  const save = jest.fn();
  return {
    save,
    whatsapp: {
      Debug: { VERSION: '2.3000.1050000000' },
      WidFactory: {
        createWid: (id: string) => {
          const [user, server] = id.split('@');
          return { user, server, toString: () => id };
        },
      },
      ApiContact: {
        getAlternateUserWid: (wid: any) =>
          wid.server === 'lid' && phoneOf
            ? { user: phoneOf, server: 'c.us' }
            : undefined,
      },
      functions: { saveContactActionV2: save },
    },
  };
}

/** A page whose evaluate() answers what the in-page function would. */
function mockPage(answer: any, closed = false) {
  const calls: any[] = [];
  return {
    calls,
    isClosed: () => closed,
    evaluate: async (_fn: unknown, arg: unknown) => {
      calls.push(arg);
      if (answer instanceof Error) throw answer;
      return answer;
    },
  };
}

function mockReq(body: any, page?: any) {
  return { body, client: page ? { page } : undefined } as any;
}

describe('toWid', () => {
  it('takes the id statusConnection resolved (an array)', () => {
    expect(toWid(['553199999999@c.us'])).toBe('553199999999@c.us');
  });

  it('turns bare digits into a phone id', () => {
    expect(toWid('+55 (31) 99999-9999')).toBe('5531999999999@c.us');
  });

  it('keeps a whole @lid', () => {
    expect(toWid('123456789012345@lid')).toBe('123456789012345@lid');
  });

  it.each([
    '120363067944453158@g.us',
    'status@broadcast',
    '5531999999999@s.whatsapp.net',
    '5531999999999@c.us; drop',
    'abc@c.us',
    '123@c.us',
    '',
    undefined,
    [],
  ])('refuses %p', (value) => {
    expect(toWid(value)).toBe('');
  });
});

describe('saveContact', () => {
  it('sends only its own fields to the page and answers the resolved id', async () => {
    const page = mockPage({ isMyContact: true, syncToAddressbook: true });
    const res = mockRes();
    await saveContact(
      mockReq(
        {
          phone: ['553199999999@c.us'],
          name: '  Ana ',
          lastName: 'Silva',
          anything: 'else',
        },
        page
      ),
      res
    );
    expect(page.calls).toEqual([
      {
        id: '553199999999@c.us',
        name: 'Ana',
        lastName: 'Silva',
        syncAddressBook: true,
      },
    ]);
    expect(res.statusCode).toBe(200);
    expect(res.body.response).toEqual({
      id: '553199999999@c.us',
      isMyContact: true,
      syncToAddressbook: true,
    });
  });

  it('refuses an id that is not a contact before touching the page', async () => {
    const page = mockPage({});
    const res = mockRes();
    await saveContact(mockReq({ phone: 'x@g.us', name: 'Ana' }, page), res);
    expect(page.calls).toEqual([]);
    expect(res.statusCode).toBe(400);
    expect(res.body).toEqual({ status: 'error', code: 'contact_invalid' });
  });

  it('refuses an empty name', async () => {
    const res = mockRes();
    await saveContact(
      mockReq({ phone: '5531999999999', name: '  ' }, mockPage({})),
      res
    );
    expect(res.body.code).toBe('contact_name_required');
  });

  it('answers 503 when there is no live page', async () => {
    const res = mockRes();
    await saveContact(mockReq({ phone: '5531999999999', name: 'Ana' }), res);
    expect(res.statusCode).toBe(503);
    expect(res.body.code).toBe('contact_not_available');
  });

  it('never returns the text of an exception', async () => {
    const res = mockRes();
    await saveContact(
      mockReq(
        { phone: '5531999999999', name: 'Ana' },
        mockPage(new Error('Ana Silva 5531999999999 exploded'))
      ),
      res
    );
    expect(res.statusCode).toBe(502);
    expect(res.body).toEqual({
      status: 'error',
      code: 'contact_operation_failed',
    });
  });

  it('maps an unknown in-page code to the generic one', async () => {
    const res = mockRes();
    await saveContact(
      mockReq(
        { phone: '5531999999999', name: 'Ana' },
        mockPage({ code: 'Ana Silva is not valid' })
      ),
      res
    );
    expect(res.body.code).toBe('contact_operation_failed');
  });
});

describe('saveContact for an @lid', () => {
  const body = { phone: '123456789012345@lid', name: 'Ana' };

  it('saves when WhatsApp Web knows the phone behind it', async () => {
    const native = nativeSave('5531999999999');
    const save = jest.fn();
    const page = pageRunning(
      {
        getPnLidEntry: async () => ({ phoneNumber: { _serialized: '5531999999999@c.us' } }),
        save,
        get: async () => ({ isMyContact: true, syncToAddressbook: true }),
      },
      native.whatsapp
    );
    const res = mockRes();
    await saveContact(mockReq(body, page), res);
    // the whole Wid, or the phone never applies the save (see the controller)
    const [sent] = native.save.mock.calls[0];
    expect(String(sent.lid)).toBe('123456789012345@lid');
    expect([sent.phoneNumber, sent.firstName]).toEqual(['5531999999999', 'Ana']);
    expect(native.save).toHaveBeenCalledTimes(1);
    expect(save).not.toHaveBeenCalled();
    expect(res.statusCode).toBe(200);
    expect(res.body.response.id).toBe('123456789012345@lid');
  });

  it.each([
    ['no phone in the entry', async () => ({ lid: {} })],
    ['no entry at all', async () => null],
    ['a lookup that throws', async () => { throw new Error('x'); }],
  ])('says so instead of failing inside save: %s', async (_case, getPnLidEntry) => {
    const save = jest.fn();
    const res = mockRes();
    await saveContact(mockReq(body, pageRunning({ getPnLidEntry, save })), res);
    expect(save).not.toHaveBeenCalled();
    expect(res.statusCode).toBe(400);
    expect(res.body).toEqual({ status: 'error', code: 'contact_lid_without_phone' });
  });

  it('does not look a phone number up', async () => {
    const getPnLidEntry = jest.fn();
    const native = nativeSave();
    const page = pageRunning(
      {
        getPnLidEntry,
        save: jest.fn(),
        get: async () => ({ isMyContact: true, syncToAddressbook: true }),
      },
      native.whatsapp
    );
    const res = mockRes();
    await saveContact(mockReq({ phone: ['5531999999999@c.us'], name: 'Ana' }, page), res);
    expect(getPnLidEntry).not.toHaveBeenCalled();
    expect(native.save.mock.calls[0][0].phoneNumber).toBe('5531999999999');
    expect(res.statusCode).toBe(200);
  });
});

describe('removeContact', () => {
  it('removes by the id the client sent', async () => {
    const page = mockPage({});
    const res = mockRes();
    await removeContact(mockReq({ phone: '123456789012345@lid' }, page), res);
    expect(page.calls).toEqual(['123456789012345@lid']);
    expect(res.statusCode).toBe(200);
  });

  it('passes on that the number is not a contact', async () => {
    const res = mockRes();
    await removeContact(
      mockReq(
        { phone: '5531999999999' },
        mockPage({ code: 'number_is_not_your_contact' })
      ),
      res
    );
    expect(res.statusCode).toBe(400);
    expect(res.body.code).toBe('number_is_not_your_contact');
  });
});
