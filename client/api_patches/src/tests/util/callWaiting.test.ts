import { installCallWaitingInPage } from '../../util/callWaiting';

const root = globalThis as any;
const TYPE = { OFFER: 1, TERMINATE: 5, TRANSPORT: 6 };
const wid = (id: string) => ({ _serialized: id, toString: () => id });
// As Puppeteer runs it: only the function's source reaches the page.
const install = (): boolean => new Function(`return (${installCallWaitingInPage.toString()})();`)();

let modules: Record<string, any>;
let engine: string[];       // what the voice engine was given, in order
let told: any[];
let sent: any[];
let logged: any[];
let state: number;
let previous: any[];

beforeEach(() => {
  jest.useFakeTimers();
  previous = [root.window, root.require];
  engine = []; told = []; sent = []; logged = [];
  state = 6;                                            // a call in progress
  modules = {
    WAWebCallCollection: { activeCall: { id: 'A', getState: () => state } },
    WAWebVoipLocalCallStateStore: { getLocalCallState: () => state, getLocalCallId: () => 'A' },
    WAWebVoipCallStateUtils: { isCallTerminal: (s: number) => [0, 7, 13].includes(s) },
    WAWebVoipSignalingEnums: { TYPE },
    WAWebWidFactory: { asUserWidOrThrow: (w: any) => wid(String(w).replace(/:\d+@/, '@')) },
    WAWebVoipActionWriteCallLogOfferNotice: { generateCallLogOfferNotice: async (d: any) => { logged.push(d); } },
    'WAWebCallLogMsgData.flow': { CallOutcome: { Missed: 'Missed', Rejected: 'Rejected', AcceptedElsewhere: 'AcceptedElsewhere' } },
    WAWap: { wap: (...parts: any[]) => parts, generateId: () => 'id', CUSTOM_STRING: (s: string) => s },
    WAWebCommsWapMd: { JID: (w: any) => String(w) },
    WADeprecatedSendIq: { deprecatedCastStanza: (node: any) => sent.push(node) },
    WAWebHandleVoipCallOffer: { handleVoipCallOffer: async (o: any) => { engine.push(`offer ${o.call_id}`); } },
    WAWebVoipHandleIncomingSignalingMessage: {
      handleVoipIncomingSignalingMessage: async (m: any) => { engine.push(`${m.what} ${m.call_id}`); },
      handleVoipIncomingEncRekey: async (m: any) => { engine.push(`rekey ${m.call_id}`); return { retryCount: 1, shouldRetry: true }; },
    },
  };
  root.window = root;
  root.require = (name: string) => modules[name];
  root.__winzappOnIncomingCall = (...args: any[]) => told.push(args);
  expect(install()).toBe(true);
});

afterEach(() => {
  delete root.__winzappCallWaiting;
  delete root.__winzappOnIncomingCall;
  [root.window, root.require] = previous;
  jest.useRealTimers();
});

const offer = (id = 'B', more: any = {}) => modules.WAWebHandleVoipCallOffer.handleVoipCallOffer({
  type: TYPE.OFFER, call_id: id, peer_jid: wid('55:3@lid'), call_creator: wid('55:3@lid'), t: 1700, e: 200, ...more,
}, {});
const message = (id: string, type = TYPE.TRANSPORT, what = 'transport', reason = '') =>
  modules.WAWebVoipHandleIncomingSignalingMessage.handleVoipIncomingSignalingMessage(
    { type, call_id: id, what }, { maybeAttrString: () => reason }, true);
const terminate = (id: string, reason = '') => message(id, TYPE.TERMINATE, 'terminate', reason);
const waiting = () => root.__winzappCallWaiting;
const tick = async (ms = 250) => { await jest.advanceTimersByTimeAsync(ms); waiting().tick(); await jest.advanceTimersByTimeAsync(0); };
const endFirst = () => { state = 0; modules.WAWebCallCollection.activeCall = null; };
const states = () => told.map((t) => [t[0], t[1], t[3]]);

test('it is kept from the engine and told as a call that waits', async () => {
  await offer();
  expect(engine).toEqual([]);
  expect(told.length).toBe(1);
  expect(told[0].slice(0, 8)).toEqual(['offer', 'INCOMING_RING', '55@lid', 'B', false, false, '', 1700]);
  expect(told[0][9]).toBe(true);
  for (let i = 0; i < 20; i += 1) await tick();
  expect(engine).toEqual([]);
});

test('the engine gets it, and what came after it in order, once the first call is over', async () => {
  await offer();
  await message('B');
  const rekey = await modules.WAWebVoipHandleIncomingSignalingMessage.handleVoipIncomingEncRekey({ type: 18, call_id: 'B' }, {});
  expect(rekey).toEqual({ retryCount: 0, shouldRetry: false });
  await message('A');                                   // the call in progress is not touched
  expect(engine).toEqual(['transport A']);
  endFirst();
  await tick();
  expect(engine.length).toBe(1);                        // still being put away
  await tick();
  expect(engine).toEqual(['transport A', 'offer B', 'transport B', 'rekey B']);
  await terminate('B');                                 // the engine's from now on
  expect(engine[4]).toBe('terminate B');
  expect(states()).toEqual([['offer', 'INCOMING_RING', 'B']]);
});

test('the engine has a moment to put the first call away, however often the poll runs', async () => {
  await offer();
  endFirst();
  for (let i = 0; i < 5; i += 1) await tick(45);
  expect(engine).toEqual([]);
  await tick(100);
  expect(engine).toEqual(['offer B']);
});

test('what arrives while the engine takes it stays behind it', async () => {
  let taken: () => void = () => undefined;
  const mod = modules.WAWebHandleVoipCallOffer;
  delete root.__winzappCallWaiting;
  mod.handleVoipCallOffer = (o: any) => new Promise<void>((done) => { taken = () => { engine.push(`offer ${o.call_id}`); done(); }; });
  modules.WAWebVoipHandleIncomingSignalingMessage = {
    handleVoipIncomingSignalingMessage: async (m: any) => { engine.push(`${m.what} ${m.call_id}`); },
    handleVoipIncomingEncRekey: async () => ({}),
  };
  expect(install()).toBe(true);
  await offer();
  endFirst();
  await tick(); await tick();
  await terminate('B');
  expect(engine).toEqual([]);
  taken();
  await jest.advanceTimersByTimeAsync(0);
  expect(engine).toEqual(['offer B', 'terminate B']);
});

test.each([
  ['', 'NOT_ANSWERED', 'Missed'],
  ['timeout', 'NOT_ANSWERED', 'Missed'],
  ['accepted_elsewhere', 'HANDLED_REMOTELY', 'AcceptedElsewhere'],
  ['rejected_elsewhere', 'REJECTED', 'Rejected'],
])('its end while it waits (%s) is told and put in the call log', async (reason, end, outcome) => {
  await offer();
  await terminate('B', reason);
  expect(states()[1]).toEqual(['ended', end, 'B']);
  expect(logged).toEqual([expect.objectContaining({ callId: 'B', callOutcome: outcome, isGroup: false })]);
  endFirst();
  await tick(); await tick();
  expect(engine).toEqual([]);
  await expect(waiting().ready('B')).rejects.toThrow('is over');
});

test('one that nobody ends does not wait for ever', async () => {
  await offer();
  await tick(90000);
  expect(states()[1]).toEqual(['ended', 'NOT_ANSWERED', 'B']);
});

test.each([
  ['no call', () => endFirst(), {}],
  ['a call that still rings', () => { state = 3; }, {}],
  ['the preview of a call link', () => { state = 10; }, {}],
  ['an offer kept while offline', () => undefined, { is_offline: true }],
  ['a call that is over', () => undefined, { is_call_ended: true }],
  ['a call WhatsApp keeps silent', () => undefined, { silence_reason: 'privacy' }],
  ['an old offer', () => undefined, { e: 40000 }],
  ['the call in progress offered again', () => undefined, { call_id: 'A' }],
])('it goes to the engine as before: %s', async (_name, change, more) => {
  change();
  await offer('B', more);
  expect(engine.length).toBe(1);
  expect(told).toEqual([]);
});

test('only one waits, and the same offer sent again is still that one', async () => {
  await offer('B');
  await offer('B');
  await offer('C');
  expect(engine).toEqual(['offer C']);
  expect(states()).toEqual([['offer', 'INCOMING_RING', 'B']]);
  endFirst();
  await tick(); await tick();
  expect(engine).toEqual(['offer C', 'offer B']);
});

test('a group call says its group', async () => {
  await offer('B', { group_jid: wid('1@g.us'), isVideoCall: true });
  expect(told[0].slice(4, 7)).toEqual([true, true, '1@g.us']);
  await terminate('B');
  expect(logged[0]).toEqual(expect.objectContaining({ isGroup: true, isVideo: true }));
});

test('answering waits until the engine has it', async () => {
  await offer();
  endFirst();
  let ready = false;
  const answer = waiting().ready('B').then(() => { ready = true; });
  await jest.advanceTimersByTimeAsync(600);
  expect(engine).toEqual(['offer B']);
  expect(ready).toBe(false);
  modules.WAWebCallCollection.activeCall = { id: 'B', getState: () => 3 };
  await jest.advanceTimersByTimeAsync(200);
  expect(ready).toBe(true);
  await answer;
});

test('answering a call that never waited does not wait', async () => {
  await waiting().ready('Z');
  await waiting().ready('');
});

test('an engine that never takes it is a failure, not a hang', async () => {
  await offer();
  const answer = expect(waiting().ready('B')).rejects.toThrow('did not reach');
  await jest.advanceTimersByTimeAsync(9000);            // the first call never ended
  await answer;
  expect(waiting().decline('B')).toBe(true);            // and it can still be declined
});

test('once it rang in the engine, nothing waits for it any more', async () => {
  await offer();
  endFirst();
  await tick(); await tick();
  modules.WAWebCallCollection.activeCall = { id: 'B', getState: () => 3 };
  await tick();
  modules.WAWebCallCollection.activeCall = null;
  await waiting().ready('B');
});

test('declining it tells the caller, and only that call', async () => {
  await offer();
  expect(waiting().decline('A')).toBe(false);
  expect(waiting().decline('B')).toBe(true);
  expect(sent).toEqual([['call', { to: '55:3@lid', id: 'id' },
    ['reject', { 'call-id': 'B', 'call-creator': '55:3@lid', count: '0' }]]]);
  expect(logged[0].callOutcome).toBe('Rejected');
  expect(states().length).toBe(1);                      // the user did it, and knows
  expect(waiting().decline('B')).toBe(false);
  endFirst();
  await tick(); await tick();
  expect(engine).toEqual([]);
});

test('an engine that refuses it ends it, and the next call can wait', async () => {
  delete root.__winzappCallWaiting;
  modules.WAWebHandleVoipCallOffer.handleVoipCallOffer = async () => { throw new Error('no'); };
  expect(install()).toBe(true);
  await offer();
  endFirst();
  await tick(); await tick();
  expect(states()[1]).toEqual(['ended', 'FAILED', 'B']);
});

test('nothing waits before what follows an offer can wait too', async () => {
  delete root.__winzappCallWaiting;
  const messages = modules.WAWebVoipHandleIncomingSignalingMessage;
  const handler = async (o: any) => { engine.push(`offer ${o.call_id}`); };
  modules.WAWebHandleVoipCallOffer = { handleVoipCallOffer: handler };
  delete modules.WAWebVoipHandleIncomingSignalingMessage;
  expect(install()).toBe(false);
  await offer();
  expect(engine).toEqual(['offer B']);
  modules.WAWebVoipHandleIncomingSignalingMessage = messages;
  expect(install()).toBe(true);
  expect(install()).toBe(true);
});

test('an offer that says it is over ends the wait', async () => {
  await offer();
  await offer('B', { is_call_ended: true, terminate_reason: 'accepted_elsewhere' });
  expect(states()[1]).toEqual(['ended', 'HANDLED_REMOTELY', 'B']);
  endFirst();
  await tick(); await tick();
  expect(engine).toEqual([]);
  await offer();                                        // called again: it rings, and can be answered
  expect(waiting().notRinging('B')).toBe(false);
});

test.each([
  ['is not there', () => { delete root.__winzappOnIncomingCall; }],
  ['fails', () => { root.__winzappOnIncomingCall = () => { throw new Error('gone'); }; }],
])('a call the client cannot be told of goes to the engine, once: the binding %s', async (_name, change) => {
  change();
  await offer();
  expect(engine).toEqual(['offer B']);
  endFirst();
  await tick(); await tick();
  expect(engine).toEqual(['offer B']);
});

test('an engine that never answers does not keep the next call from waiting', async () => {
  delete root.__winzappCallWaiting;
  modules.WAWebHandleVoipCallOffer = { handleVoipCallOffer: (o: any) => {
    engine.push(`offer ${o.call_id}`); return new Promise(() => undefined); } };
  modules.WAWebVoipHandleIncomingSignalingMessage = {
    handleVoipIncomingSignalingMessage: async (m: any) => { engine.push(`${m.what} ${m.call_id}`); },
    handleVoipIncomingEncRekey: async () => ({}),
  };
  expect(install()).toBe(true);
  await offer('B');
  endFirst();
  await tick(); await tick();
  for (let i = 0; i < 100; i += 1) await message('B');
  await tick(15000);
  expect(engine.length).toBe(61);                       // the offer and the 60 messages kept
  state = 6;
  await offer('C');
  expect(states()[1]).toEqual(['offer', 'INCOMING_RING', 'C']);
});
