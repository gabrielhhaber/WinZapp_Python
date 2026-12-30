import { installCallEndReasons, installCallEndReasonsInPage } from '../../util/callEndReason';

const ENDING = 'WAWebVoipActionWriteCallLogEventCallEnding';
const MISSED = 'WAWebVoipActionWriteCallLogEventCallMissed';
const root = globalThis as any;

// As Puppeteer runs it: only the function's source reaches the page.
const installInPage = (): boolean =>
  new Function(`return (${installCallEndReasonsInPage.toString()})();`)();

let modules: Record<string, any>;
let logged: any[];
let previous: any[];

beforeEach(() => {
  jest.useFakeTimers();
  previous = [root.window, root.require];
  logged = [];
  modules = {
    [ENDING]: { generateCallLogFromNativeCallEndingEvent: (d: any) => { logged.push(d); return 'ending'; } },
    [MISSED]: { generateCallLogFromEventCallMissed: (d: any) => { logged.push(d); return 'missed'; } },
  };
  root.window = root;
  root.require = (name: string) => modules[name];
});

afterEach(() => {
  delete root.__winzappCallEnds;
  [root.window, root.require] = previous;
  jest.useRealTimers();
});

const ending = (callId: string, result: number, connectTime: number | null = null) =>
  modules[ENDING].generateCallLogFromNativeCallEndingEvent({ callId, result, connectTime });
const missed = (CallId: string, CallTermReason: number) =>
  modules[MISSED].generateCallLogFromEventCallMissed({ CallId, CallTermReason });
/** What is sent for an end of `id`, now or once its wait is over. */
const told = (id: string, state = 'ENDED') => {
  const sent: string[][] = [];
  root.__winzappCallEnds.tell(id, state, (s: string, reason: string) => sent.push([s, reason]));
  jest.advanceTimersByTime(2000);
  expect(sent.length).toBe(1);
  return sent[0];
};

// CallLogResult, WAWebVoipWaCallEnums
test.each([
  ['canceled', 1, null, 'ENDED'],
  ['missed', 2, null, 'NOT_ANSWERED'],
  ['unavailable', 3, null, 'NOT_ANSWERED'],
  ['rejected', 4, null, 'REJECTED'],
  ['connected', 5, 12, 'ENDED'],
  ['accepted elsewhere', 6, null, 'HANDLED_REMOTELY'],
  ['failed', 7, null, 'FAILED'],
  ['lonely', 8, null, 'ENDED'],
  ['screened elsewhere', 9, null, 'HANDLED_REMOTELY'],
  ['unavailable after talking', 3, 40, 'FAILED'],
  ['rejected after talking', 4, 40, 'ENDED'],
  ['unknown', 99, null, 'ENDED'],
])('an ending of result %s says so', (_name, result, connectTime, state) => {
  expect(installInPage()).toBe(true);
  expect(ending('C', result as number, connectTime as any)).toBe('ending');
  expect(told('C')).toEqual([state, '']);
  expect(logged.length).toBe(1);          // the call log is still written
});

// CALL_TERM_REASON, WAWebWamEnumCallTermReason
test.each([[14, 'HANDLED_REMOTELY'], [34, 'HANDLED_REMOTELY'], [15, 'REJECTED'], [27, 'NOT_ANSWERED'], [5, 'NOT_ANSWERED']])(
  'a missed call of term reason %s says so', (reason, state) => {
    installInPage();
    expect(missed('C', reason as number)).toBe('missed');
    expect(told('C')).toEqual([state, '']);
  });

test('the reason of a call taken elsewhere is kept, whichever event comes first', () => {
  installInPage();
  missed('A', 14); ending('A', 2);
  ending('B', 2); missed('B', 14);
  ending('C', 6); missed('C', 5);
  expect([told('A')[0], told('B')[0], told('C')[0]])
    .toEqual(['HANDLED_REMOTELY', 'HANDLED_REMOTELY', 'HANDLED_REMOTELY']);
});

test('a busy person is told apart from one who declines', () => {
  installInPage();
  root.__winzappCallEnds.seen('C', { peerBusy: true }, 'CALLING');
  ending('C', 4);
  expect(told('C')).toEqual(['REJECTED', 'busy']);
});

test('an end told before its reason waits for it, but not for long', () => {
  installInPage();
  const sent: string[][] = [];
  const send = (s: string, reason: string) => sent.push([s, reason]);
  root.__winzappCallEnds.tell('C', 'ENDED', send);
  jest.advanceTimersByTime(200);
  expect(sent).toEqual([]);
  ending('C', 4);
  jest.advanceTimersByTime(100);
  expect(sent).toEqual([['REJECTED', '']]);
  root.__winzappCallEnds.tell('nobody knows', 'ENDED', send);
  jest.advanceTimersByTime(1000);
  expect(sent[1]).toEqual(['ENDED', '']);
});

test('only a plain end of a known call waits', () => {
  installInPage();
  const sent: string[][] = [];
  const send = (s: string, reason: string) => sent.push([s, reason]);
  ending('C', 4);
  root.__winzappCallEnds.tell('C', 'ACTIVE', send);
  root.__winzappCallEnds.tell('C', 'HANDLED_REMOTELY', send);
  root.__winzappCallEnds.tell('', 'ENDED', send);
  expect(sent).toEqual([['ACTIVE', ''], ['HANDLED_REMOTELY', ''], ['ENDED', '']]);
});

test('a call that is on again forgets its earlier end, not the one that is coming', () => {
  installInPage();
  missed('C', 14);
  root.__winzappCallEnds.seen('C', {}, 'ACTIVE');       // the end is just being told
  expect(told('C')[0]).toBe('HANDLED_REMOTELY');
  jest.advanceTimersByTime(60000);
  root.__winzappCallEnds.seen('C', {}, 'ACTIVE');       // joined here
  expect(told('C')[0]).toBe('ENDED');
});

test('the calls remembered are bounded, the oldest going first', () => {
  installInPage();
  for (let i = 0; i <= 200; i += 1) ending(`C${i}`, 4);
  expect(told('C0')[0]).toBe('ENDED');
  expect(told('C1')[0]).toBe('REJECTED');
});

test('it is installed once, and only counts as installed with both modules', () => {
  const late = modules[MISSED];
  delete modules[MISSED];
  expect(installInPage()).toBe(false);
  ending('C', 4);
  modules[MISSED] = late;
  expect(installInPage()).toBe(true);
  expect(installInPage()).toBe(true);
  expect(told('C')[0]).toBe('REJECTED');                // what was known is kept
  ending('D', 4);
  expect(logged.length).toBe(2);
});

test('the marks of another patch on the same function stay', () => {
  modules[ENDING].generateCallLogFromNativeCallEndingEvent.__winzappGroups = true;
  installInPage();
  expect(modules[ENDING].generateCallLogFromNativeCallEndingEvent.__winzappGroups).toBe(true);
});

test('a session wired again does not listen to the page twice, and one install goes on', async () => {
  const answers: Array<(ok: boolean) => void> = [];
  const page = {
    on: jest.fn(),
    evaluate: jest.fn(() => new Promise<boolean>((resolve) => { answers.push(resolve); })),
  };
  const client = { page, session: 's' };
  installCallEndReasons(client, null);
  installCallEndReasons(client, null);
  expect(page.on).toHaveBeenCalledTimes(1);
  answers.forEach((answer) => answer(false));
  await Promise.resolve(); await Promise.resolve();
  jest.advanceTimersByTime(1000);
  expect(page.evaluate).toHaveBeenCalledTimes(3);       // two calls, one of them retried
});
