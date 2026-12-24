// Replaces the upstream test of the same name: WinZapp forwards and lists chats
// through its own functions in the page (util/forwardRuntime.ts, listChats()).
import { forwardMessages, listChats } from '../../controller/deviceController';

function createResponse() {
  const res: any = { status: jest.fn(), json: jest.fn() };
  res.status.mockReturnValue(res);
  res.json.mockReturnValue(res);
  return res;
}

function createRequest(body: any, evaluate: jest.Mock) {
  return {
    body,
    client: { page: { evaluate } },
    logger: { info: jest.fn(), warn: jest.fn(), error: jest.fn() },
  } as any;
}

describe('forwardMessages', () => {
  // The recipient arrives as the list statusConnection resolved.
  const body = { phone: ['120363000000000000@g.us'], messageId: 'message-id' };

  it('forwards once, to the whole id of the chat', async () => {
    const evaluate = jest.fn().mockResolvedValue({ ok: true, response: 'sent' });
    const res = createResponse();

    await forwardMessages(createRequest(body, evaluate), res);

    expect(evaluate).toHaveBeenCalledTimes(1);
    const [expression] = evaluate.mock.calls[0];
    const args = JSON.parse(expression.slice(expression.lastIndexOf(')(') + 2, -1));
    expect(args).toEqual({
      chatId: '120363000000000000@g.us',
      messageIds: ['message-id'],
      keepVoice: false,
    });
    expect(res.status).toHaveBeenCalledWith(201);
    expect(res.json).toHaveBeenCalledWith({ status: 'success', response: 'sent' });
  });

  it.each([
    ['the page refuses it', () => Promise.reject(new Error('refused'))],
    ['nothing was sent', () => Promise.resolve({ ok: false, detail: 'refused' })],
  ])('says so, without a second try, when %s', async (_case, answer) => {
    const evaluate = jest.fn().mockImplementation(answer);
    const res = createResponse();

    await forwardMessages(createRequest(body, evaluate), res);

    expect(evaluate).toHaveBeenCalledTimes(1);
    expect(res.status).toHaveBeenCalledWith(500);
    expect(res.json.mock.calls[0][0].detail).toBe('refused');
  });
});

describe('listChats', () => {
  it('hands every supported filter to the page', async () => {
    const options = {
      onlyNewsletter: true,
      onlyCommunities: false,
      onlyArchived: false,
      ignoreGroupMetadata: true,
      count: 20,
    };
    const chats = [{ id: { _serialized: '123@newsletter' }, t: 5 }];
    const evaluate = jest.fn().mockResolvedValue({ chats, error: null, diag: {} });
    const res = createResponse();

    await listChats(createRequest(options, evaluate), res);

    expect(evaluate.mock.calls[0][1].listOptions).toEqual(options);
    expect(res.status).toHaveBeenCalledWith(200);
    expect(res.json.mock.calls[0][0]).toHaveLength(1);
  });
});
