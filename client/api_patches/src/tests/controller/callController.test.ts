import { acceptCall, muteCall, rejectCall } from '../../controller/callController';
import * as media from '../../util/callMediaBridge';

jest.mock('../../util/callMediaBridge', () => ({
  ensureCallMediaBridge: jest.fn(async () => true),
  setCallMediaBridgeActive: jest.fn(async (_client: any, on: boolean) => on),
  warmCallVoipRuntime: jest.fn(async () => undefined),
}));

const root = globalThis as any;
let previous: any[];
let stack: any;
let active: any;

beforeEach(() => {
  previous = [root.window, root.require, root.WPP];
  active = { id: 'A', getState: () => 6 };
  stack = { acceptCall: jest.fn(async () => 0), rejectCallWithEndReason: jest.fn(), setCallMute: jest.fn(async () => 0) };
  root.window = root;
  root.require = (name: string) => (name === 'WAWebCallCollection'
    ? { activeCall: active, getModelsArray: () => [active] } : null);
  root.WPP = { call: {}, whatsapp: { functions: { getVoipStackInterface: async () => stack } } };
});
afterEach(() => {
  delete root.__winzappCallWaiting;
  delete root.__winzappMuteRequests;
  [root.window, root.require, root.WPP] = previous;
  jest.clearAllMocks();
});

async function post(handler: any, body: any) {
  // As Puppeteer runs it: only the function's source reaches the page.
  const page = { evaluate: async (fn: any, ...args: any[]) => new Function(`return (${fn.toString()});`)()(...args), on: jest.fn() };
  const answer: any = {};
  const res: any = {
    status: (code: number) => { answer.code = code; return res; },
    json: (sent: any) => { answer.body = sent; return res; },
  };
  const logger = { info: jest.fn(), warn: jest.fn(), error: jest.fn() };
  await handler({ body, client: { page, session: 's' }, logger } as any, res);
  return answer;
}
const bridgeStops = () => (media.setCallMediaBridgeActive as jest.Mock).mock.calls.filter(([, on]) => on === false).length;

test('declining a call that waits leaves the call in progress and its sound alone', async () => {
  root.__winzappCallWaiting = { decline: jest.fn(() => true), ready: jest.fn() };
  const answer = await post(rejectCall, { callId: 'B' });
  expect(answer.code).toBe(200);
  expect(root.__winzappCallWaiting.decline).toHaveBeenCalledWith('B');
  expect(bridgeStops()).toBe(0);
  expect(stack.rejectCallWithEndReason).not.toHaveBeenCalled();
});

test('declining a call that rings uses the function this WhatsApp Web has', async () => {
  active = { id: 'A', getState: () => 3 };
  expect((await post(rejectCall, { callId: 'A' })).code).toBe(200);
  expect(stack.rejectCallWithEndReason).toHaveBeenCalledWith(2);
  expect(bridgeStops()).toBe(1);
  stack = { rejectCall: jest.fn() };                    // an older one
  expect((await post(rejectCall, { callId: 'A' })).code).toBe(200);
  expect(stack.rejectCall).toHaveBeenCalledTimes(1);
});

test('answering waits for a call that waited, and never answers another in its place', async () => {
  root.__winzappCallWaiting = { ready: async () => { active = { id: 'B', getState: () => 3 }; } };
  expect((await post(acceptCall, { callId: 'B' })).code).toBe(200);
  expect(stack.acceptCall).toHaveBeenCalledTimes(1);
  root.__winzappCallWaiting = { ready: async () => { throw new Error('The call that was waiting is over'); } };
  expect((await post(acceptCall, { callId: 'C' })).code).toBeGreaterThanOrEqual(400);
  expect(stack.acceptCall).toHaveBeenCalledTimes(1);
});

test('the microphone is muted in the call named, and in no other', async () => {
  expect((await post(muteCall, { callId: 'A', muted: true })).code).toBe(200);
  expect((await post(muteCall, { callId: 'A', muted: false })).code).toBe(200);
  expect(stack.setCallMute.mock.calls).toEqual([[true], [false]]);
  expect((await post(muteCall, { callId: 'B', muted: true })).code).toBeGreaterThanOrEqual(400);
  active = { id: 'A', getState: () => 13 };
  expect((await post(muteCall, { callId: 'A', muted: true })).code).toBeGreaterThanOrEqual(400);
  expect(stack.setCallMute).toHaveBeenCalledTimes(2);
});

test('a refusal of the engine is told', async () => {
  stack.setCallMute = jest.fn(async () => 670028);
  expect((await post(muteCall, { callId: 'A', muted: false })).code).toBeGreaterThanOrEqual(400);
});

test('declining waits for a call that waited, as answering does', async () => {
  root.__winzappCallWaiting = { decline: () => false, ready: async () => { active = { id: 'B', getState: () => 3 }; } };
  expect((await post(rejectCall, { callId: 'B' })).code).toBe(200);
  expect(stack.rejectCallWithEndReason).toHaveBeenCalledTimes(1);
  root.__winzappCallWaiting.ready = async () => { throw new Error('The call that was waiting is over'); };
  expect((await post(rejectCall, { callId: 'C' })).code).toBeGreaterThanOrEqual(400);
  expect(stack.rejectCallWithEndReason).toHaveBeenCalledTimes(1);
});

test.each([
  ['the call changed', () => { active = { id: 'B', getState: () => 6 }; }, 0],
  ['the microphone was changed again', () => { root.__winzappMuteRequests += 1; }, 0],
  ['nothing changed', () => undefined, 1],
])('the microphone waits for the engine, and meanwhile %s', async (_name, change, times) => {
  root.WPP.whatsapp.functions.getVoipStackInterface = async () => { change(); return stack; };
  await post(muteCall, { callId: 'A', muted: true });
  expect(stack.setCallMute).toHaveBeenCalledTimes(times);
});
