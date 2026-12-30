// What reaches the client when a call ends, from WhatsApp Web's call model and
// call log to the two socket events: onIncomingCallDirect() whole, with the
// functions it runs in the page run from their source, as Puppeteer does.
import { installCallEndReasonsInPage } from '../../util/callEndReason';
import CreateSessionUtil from '../../util/createSessionUtil';

jest.mock('@wppconnect-team/wppconnect', () => ({ create: jest.fn(), SocketState: {}, StatusFind: {} }));
jest.mock('../../controller/sessionController', () => ({ download: jest.fn() }));
jest.mock('child_process', () => ({ exec: jest.fn(), execFile: jest.fn(), execSync: jest.fn() }));
jest.mock('../../util/functions', () => ({
  probeIsConnected: jest.fn(), autoDownload: jest.fn(), callWebHook: jest.fn(), startHelper: jest.fn(),
}));
jest.mock('../../util/tokenStore/factory', () => ({ __esModule: true, default: jest.fn() }));

const root = globalThis as any;
const runInPage = (fn: any, ...args: any[]) =>
  new Function(`return (${fn.toString()});`)()(...args);

let clean: () => void = () => undefined;

async function inPage() {
  jest.useFakeTimers();
  const before = new Set(Object.keys(root));
  const kept = [root.window, root.require];
  const calls: any = { activeCall: null, on: jest.fn() };
  const modules: Record<string, any> = {
    WAWebCallCollection: calls,
    WAWebVoipActionWriteCallLogEventCallEnding: { generateCallLogFromNativeCallEndingEvent: jest.fn() },
    WAWebVoipActionWriteCallLogEventCallMissed: { generateCallLogFromEventCallMissed: jest.fn() },
  };
  const emitted: any[] = [];
  root.window = root;
  root.require = (name: string) => modules[name];
  root.WPP = { on: jest.fn(), whatsapp: { functions: {
    getVoipStackInterface: async () => ({ getCallInfo: async () => '' }),
  } } };
  const page = {
    exposeFunction: async (name: string, fn: any) => { root[name] = fn; },
    evaluate: async (fn: any, ...args: any[]) => runInPage(fn, ...args),
    on: jest.fn(), isClosed: () => false,
  };
  const req: any = {
    io: { to: () => ({ emit: (name: string, payload: any) => emitted.push([name, payload.data]) }) },
    logger: { info: jest.fn(), warn: jest.fn(), error: jest.fn() },
  };
  clean = () => {
    jest.clearAllTimers();
    jest.useRealTimers();
    for (const key of Object.keys(root)) if (!before.has(key)) delete root[key];
    [root.window, root.require] = kept;
  };
  await new CreateSessionUtil().onIncomingCallDirect({ page, session: 's' } as any, req);
  await jest.advanceTimersByTimeAsync(0);
  expect(runInPage(installCallEndReasonsInPage)).toBe(true);
  return { emitted, calls, modules };
}

const jid = (id: string) => ({ _serialized: id });
const model = (state: number, fields: any = {}) => ({
  id: 'CALL', peerJid: jid('5511@c.us'), outgoing: true, offerTime: Math.floor(Date.now() / 1000),
  getState() { return this.state; }, state, ...fields,
});
const ends = (emitted: any[]) => emitted
  .filter(([, data]) => !['CALLING', 'INCOMING_RING'].includes(data.state))
  .map(([name, data]) => [name, data.state, data.endReason]);

afterEach(() => clean());

test('the person called declines: the client is told so, not only that it ended', async () => {
  const at = await inPage();
  at.calls.activeCall = model(1);
  await jest.advanceTimersByTimeAsync(300);
  // as measured on 2026-09-21: the model just goes, with no state of an end
  at.calls.activeCall = null;
  at.modules.WAWebVoipActionWriteCallLogEventCallEnding
    .generateCallLogFromNativeCallEndingEvent({ callId: 'CALL', result: 4, connectTime: null });
  await jest.advanceTimersByTimeAsync(1500);
  expect(ends(at.emitted)).toEqual([['callstate', 'REJECTED', undefined]]);
});

test('the person called is busy: the busy tone is the only sign of it', async () => {
  const at = await inPage();
  at.calls.activeCall = model(1);
  await jest.advanceTimersByTimeAsync(300);
  at.calls.activeCall.peerBusy = true;
  await jest.advanceTimersByTimeAsync(300);
  at.calls.activeCall.peerBusy = false;
  at.calls.activeCall = null;
  at.modules.WAWebVoipActionWriteCallLogEventCallEnding
    .generateCallLogFromNativeCallEndingEvent({ callId: 'CALL', result: 1, connectTime: null });
  await jest.advanceTimersByTimeAsync(1500);
  expect(ends(at.emitted)).toEqual([['callstate', 'REJECTED', 'busy']]);
});

test('a received call declined on the phone: both events of its end say it', async () => {
  const at = await inPage();
  const call = model(3, { outgoing: false });
  at.calls.activeCall = call;
  await jest.advanceTimersByTimeAsync(600);
  expect(at.emitted.some(([name, d]) => name === 'incomingcall' && d.state === 'INCOMING_RING')).toBe(true);
  call.state = 13;
  at.calls.activeCall = null;
  await jest.advanceTimersByTimeAsync(300);           // the state first, its reason later
  expect(ends(at.emitted)).toEqual([]);
  at.modules.WAWebVoipActionWriteCallLogEventCallMissed
    .generateCallLogFromEventCallMissed({ CallId: 'CALL', CallTermReason: 15 });
  await jest.advanceTimersByTimeAsync(1500);
  const said = ends(at.emitted);
  expect(said.every(([, state]) => state === 'REJECTED')).toBe(true);
  // in either order: the client speaks from the first of the two
  expect(new Set(said.map(([name]) => name))).toEqual(new Set(['incomingcall', 'callstate']));
});

test('an end nobody explains is still told', async () => {
  const at = await inPage();
  at.calls.activeCall = model(1);
  await jest.advanceTimersByTimeAsync(300);
  at.calls.activeCall = null;
  await jest.advanceTimersByTimeAsync(2000);
  expect(ends(at.emitted)).toEqual([['callstate', 'ENDED', undefined]]);
});
