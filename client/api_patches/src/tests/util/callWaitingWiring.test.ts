// A call that waits during another one, from WhatsApp Web's modules to the socket events
// and the call routes: wireListeners() whole, with the functions it runs in the page run
// from their source, as Puppeteer does.
import { endCall, rejectCall } from '../../controller/callController';
import * as media from '../../util/callMediaBridge';
import CreateSessionUtil from '../../util/createSessionUtil';

jest.mock('../../util/callMediaBridge', () => ({
  ensureCallMediaBridge: jest.fn(async () => true),
  setCallMediaBridgeActive: jest.fn(async (_client: any, on: boolean) => on),
  warmCallVoipRuntime: jest.fn(async () => undefined),
}));
jest.mock('@wppconnect-team/wppconnect', () => ({ create: jest.fn(), SocketState: {}, StatusFind: {} }));
jest.mock('../../controller/sessionController', () => ({ download: jest.fn() }));
jest.mock('child_process', () => ({ exec: jest.fn(), execFile: jest.fn(), execSync: jest.fn() }));
jest.mock('../../util/functions', () => ({
  probeIsConnected: jest.fn(), autoDownload: jest.fn(), callWebHook: jest.fn(), startHelper: jest.fn(),
}));
jest.mock('../../util/tokenStore/factory', () => ({ __esModule: true, default: jest.fn() }));

const root = globalThis as any;
const run = (fn: any, ...args: any[]) => new Function(`return (${fn.toString()});`)()(...args);
const wid = (id: string) => ({ _serialized: id, toString: () => id });
const model = (id: string, state: number, outgoing: boolean): any => ({
  id, peerJid: wid('55@lid'), outgoing, offerTime: Math.floor(Date.now() / 1000), state, getState() { return this.state; },
});
const page = {
  exposeFunction: async (name: string, fn: any) => { root[name] = fn; },
  evaluate: async (fn: any, ...args: any[]) => run(fn, ...args), on: jest.fn(), isClosed: () => false,
};
const logger = { info: jest.fn(), warn: jest.fn(), error: jest.fn() };

let before: Set<string>;
let kept: any[];
let engineState: number;
let engineAnswersIn: number;
let takesIn: number;            // from the offer to the model of the call
let calls: any;
let modules: any;
let stack: any;
let emitted: any[];

beforeEach(async () => {
  jest.useFakeTimers();
  before = new Set(Object.keys(root));
  kept = [root.window, root.require];
  engineState = 6; engineAnswersIn = 5; takesIn = 80; emitted = [];
  calls = { activeCall: null, on: jest.fn(), getModelsArray: () => [] };
  modules = {
    WAWebCallCollection: calls,
    WAWebVoipLocalCallStateStore: { getLocalCallState: () => engineState, getLocalCallId: () => 'A' },
    WAWebVoipCallStateUtils: { isCallTerminal: (s: number) => [0, 7, 13].includes(s) },
    WAWebVoipSignalingEnums: { TYPE: { OFFER: 1, TERMINATE: 5 } },
    WAWebWidFactory: { asUserWidOrThrow: (w: any) => w },
    WAWebVoipActionWriteCallLogEventCallEnding: { generateCallLogFromNativeCallEndingEvent: jest.fn() },
    WAWebVoipActionWriteCallLogEventCallMissed: { generateCallLogFromEventCallMissed: jest.fn() },
    WAWebHandleVoipCallOffer: { handleVoipCallOffer: async (o: any) => {
      await new Promise((done) => setTimeout(done, takesIn));
      engineState = 3;
      calls.activeCall = model(o.call_id, 3, false);
    } },
    WAWebVoipHandleIncomingSignalingMessage: {
      handleVoipIncomingSignalingMessage: async () => null, handleVoipIncomingEncRekey: async () => ({}),
    },
  };
  stack = {
    getCallInfo: () => new Promise((done) => setTimeout(() => done(''), engineAnswersIn)),
    endCall: jest.fn(async () => 0), rejectCallWithEndReason: jest.fn(async () => 0),
  };
  root.window = root;
  root.require = (name: string) => modules[name];
  root.WPP = { on: jest.fn(), call: {}, whatsapp: { functions: { getVoipStackInterface: async () => stack } } };
  const util: any = new CreateSessionUtil();
  for (const other of ['listenMessages', 'listenAcks', 'onPresenceChanged']) util[other] = jest.fn(async () => undefined);
  const io = { to: () => ({ emit: (name: string, payload: any) => emitted.push([name, payload.data]) }) };
  await util.wireListeners({ io, logger, serverOptions: { webhook: {} } } as any, { page, session: 's' } as any).catch(() => undefined);
  await jest.advanceTimersByTimeAsync(0);
  calls.activeCall = model('A', 6, true);
  await jest.advanceTimersByTimeAsync(600);
  jest.clearAllMocks();
});
afterEach(() => {
  jest.clearAllTimers();
  jest.useRealTimers();
  for (const key of Object.keys(root)) if (!before.has(key)) delete root[key];
  [root.window, root.require] = kept;
});

const offer = (id: string) => modules.WAWebHandleVoipCallOffer.handleVoipCallOffer({
  type: 1, call_id: id, peer_jid: wid('66:1@lid'), call_creator: wid('66:1@lid'), t: Math.floor(Date.now() / 1000), e: 100 }, {});
const endFirst = (lastState: number) => { calls.activeCall.state = lastState; calls.activeCall = null; engineState = 0; };
async function post(handler: any, body: any) {
  const answer: any = {};
  const res: any = {
    status: (code: number) => { answer.code = code; return res; },
    json: (sent: any) => { answer.body = sent; return res; },
  };
  const done = handler({ body, client: { page, session: 's' }, logger } as any, res);
  await jest.advanceTimersByTimeAsync(20000);
  await done;
  return answer;
}

test('the session installs it, and its first event says that the call waits', async () => {
  await offer('B');
  const [, told] = emitted.find(([name]) => name === 'incomingcall');
  expect([told.id, told.state, told.waiting]).toEqual(['B', 'INCOMING_RING', true]);
});

// [the last state its model had, ms for the engine to say that no call goes on, ms to take B]
test.each([[13, 5, 80], [0, 5, 20], [0, 300, 80], [0, 400, 200], [0, 600, 400], [6, 5, 80], [6, 300, 80]])(
  'the end of the first call is told whoever is faster (state %s, %s ms, %s ms)', async (last, answers, takes) => {
    engineAnswersIn = answers; takesIn = takes;
    await offer('B');
    emitted.length = 0;
    endFirst(last);
    await jest.advanceTimersByTimeAsync(10000);
    const states = emitted.filter(([name]) => name === 'callstate').map(([, told]) => `${told.id} ${told.state}`);
    // in either order: the first end waits for its reason, and the client already has B
    expect(states.sort()).toEqual(['A ENDED', 'B INCOMING_RING']);
  });

test.each([80, 5000])('a hang-up of the first call never ends the one that waited (taken in %s ms)', async (takes) => {
  takesIn = takes;
  await offer('B');
  endFirst(0);
  await jest.advanceTimersByTimeAsync(1000);
  const answer = await post(endCall, { callId: 'A' });
  expect([answer.code, answer.body.response.handled]).toEqual([200, false]);
  expect(stack.endCall).not.toHaveBeenCalled();
  await post(endCall, { callId: 'B' });
  expect(stack.endCall).toHaveBeenCalledTimes(1);
});

test('declining a call that ended while it waited leaves the sound of the current one', async () => {
  await offer('B');
  await modules.WAWebVoipHandleIncomingSignalingMessage.handleVoipIncomingSignalingMessage(
    { type: 5, call_id: 'B' }, { maybeAttrString: () => null });
  const answer = await post(rejectCall, { callId: 'B' });
  expect(answer.code).toBe(200);
  expect(media.setCallMediaBridgeActive).not.toHaveBeenCalled();
  expect(stack.rejectCallWithEndReason).not.toHaveBeenCalled();
});
