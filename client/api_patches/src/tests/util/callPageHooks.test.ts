import { installCallEndReasonsInPage } from '../../util/callEndReason';
import { installCallPageHooks } from '../../util/callPageHooks';
import { installCallWaitingInPage } from '../../util/callWaiting';

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

function session(evaluate: (hook: any) => Promise<boolean>) {
  const listeners: Array<() => void> = [];
  const page = {
    on: jest.fn((_event: string, fn: () => void) => { listeners.push(fn); }),
    evaluate: jest.fn(evaluate), isClosed: jest.fn(() => false),
  };
  return { page, client: { page, session: 's' }, load: () => listeners.forEach((fn) => fn()) };
}

test('each one goes on trying until its modules are there, on its own', async () => {
  let late = 3;
  const { page, client } = session(async (hook) => hook === installCallEndReasonsInPage || (late -= 1) <= 0);
  const logger = { info: jest.fn(), warn: jest.fn() };
  installCallPageHooks(client, logger);
  await jest.advanceTimersByTimeAsync(10000);
  const runs = (hook: any) => page.evaluate.mock.calls.filter(([h]) => h === hook).length;
  expect([runs(installCallEndReasonsInPage), runs(installCallWaitingInPage)]).toEqual([1, 3]);
  expect(logger.info).toHaveBeenCalledTimes(2);
});

test('a session wired again listens to the page once, and one install goes on', async () => {
  const { page, client } = session(async () => false);
  installCallPageHooks(client, null);
  installCallPageHooks(client, null);
  expect(page.on).toHaveBeenCalledTimes(1);
  await jest.advanceTimersByTimeAsync(1000);
  expect(page.evaluate).toHaveBeenCalledTimes(6);       // 2 hooks: two starts, one of them retried
});

test('a page loaded again gets them again, and a closed one is left alone', async () => {
  const { page, client, load } = session(async () => true);
  installCallPageHooks(client, null);
  await jest.advanceTimersByTimeAsync(0);
  load();
  await jest.advanceTimersByTimeAsync(0);
  expect(page.evaluate).toHaveBeenCalledTimes(4);
  page.isClosed.mockReturnValue(true);
  load();
  await jest.advanceTimersByTimeAsync(60000);
  expect(page.evaluate).toHaveBeenCalledTimes(4);
});

test('an error during an install does not end it, and is logged once for each', async () => {
  let failures = 6;
  const { page, client } = session(async () => {
    if ((failures -= 1) >= 0) throw new Error('context destroyed');
    return true;
  });
  const logger = { info: jest.fn(), warn: jest.fn() };
  installCallPageHooks(client, logger);
  await jest.advanceTimersByTimeAsync(5000);
  expect(page.evaluate).toHaveBeenCalledTimes(8);
  expect(logger.warn).toHaveBeenCalledTimes(2);
  expect(logger.info).toHaveBeenCalledTimes(2);
});
