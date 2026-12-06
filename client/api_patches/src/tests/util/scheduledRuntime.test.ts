import { readScheduledMessages, scheduleMessage, unscheduleMessage } from '../../util/scheduledRuntime';
import { scheduleFields } from '../../controller/scheduleController';

// The shapes WhatsApp Web's own modules had over CDP on 2026-12-06.
const MSG = 'true_123@lid_3EB0AAAA_out';
const calls: any[] = [];

function withPage(run: (pending: any[]) => Promise<void>, { atLimit = false, available = true } = {}) {
  const root = globalThis as any;
  const previous = [root.require, root.WPP];
  calls.length = 0;
  const pending: any[] = [];
  const modules: any = {
    JSResourceForInteraction: () => ({ __setRef: () => ({ load: async () => calls.push(['load']) }) }),
    WAWebWidToJid: { widToChatJid: (w: any) => w.jid },
    WAWebScheduledMessagesGatingUtils: {
      getScheduledMessagesMinDurationSeconds: () => 600,
      getScheduledMessagesMaxDurationSeconds: () => 1209600,
    },
    WAWebIsScheduledMessagesAvailableForChat: { isScheduledMessagesAvailableForChat: () => available },
    WAWebScheduledMsgStore: {
      isChatAtScheduleLimit: async () => atLimit,
      getScheduledMessagesForChat: async () => pending,
      getScheduledMsgDataForChat: async () => pending.map((r) => ({
        msgId: r.msgId, status: r.status, scheduledTimestampS: r.scheduledTimestampS, msgData: { body: r.text },
      })),
    },
    WAWebSendScheduledMsgAction: { sendScheduledTextMsgToChat: async (o: any) => {
      calls.push(['schedule', o.text, o.scheduledTimestampS]);
      pending.push({ msgId: MSG, status: 'PENDING', scheduledTimestampS: o.scheduledTimestampS, text: o.text });
      return true;
    } },
    WAWebScheduledMsgRevealKeyStore: { getRevealKeyByMsgId: async (id: string) => pending.find((r) => r.msgId === id) },
    WAWebUnscheduleMsgAction: { unscheduleMsgAction: async (_c: any, id: string) => {
      calls.push(['unschedule', id]);
      pending.splice(0, pending.length);
    } },
  };
  root.require = (name: string) => modules[name];
  root.WPP = { chat: { find: async (id: string) => (id === 'c@g.us' ? { id: { jid: 'c@g.us' } } : undefined) } };
  return run(pending).finally(() => { [root.require, root.WPP] = previous; });
}

const soon = () => Math.floor(Date.now() / 1000) + 3600;

test('a message is scheduled through WhatsApp Web own action and its id answered', () => withPage(async () => {
  const when = soon();
  const out: any = await scheduleMessage({ chatId: 'c@g.us', text: 'oi', scheduledTime: when });
  expect(out).toEqual({ ok: true, id: MSG });
  expect(calls).toContainEqual(['schedule', 'oi', when]);
}));

test('the window and the per-chat limit come from WhatsApp, not from a guess', async () => {
  await withPage(async () => {
    const early: any = await scheduleMessage({ chatId: 'c@g.us', text: 'oi', scheduledTime: Math.floor(Date.now() / 1000) + 60 });
    expect(early).toEqual({ ok: false, error: 'schedule_out_of_window', min: 600, max: 1209600 });
    const late: any = await scheduleMessage({ chatId: 'c@g.us', text: 'oi', scheduledTime: soon() + 15 * 86400 });
    expect(late.error).toBe('schedule_out_of_window');
  });
  await withPage(async () => {
    expect(await scheduleMessage({ chatId: 'c@g.us', text: 'oi', scheduledTime: soon() })).toEqual({ ok: false, error: 'schedule_limit' });
  }, { atLimit: true });
  await withPage(async () => {
    expect(await scheduleMessage({ chatId: 'c@g.us', text: 'oi', scheduledTime: soon() })).toEqual({ ok: false, error: 'schedule_unavailable' });
  }, { available: false });
  await withPage(async () => {
    expect(await scheduleMessage({ chatId: 'x@g.us', text: 'oi', scheduledTime: soon() })).toEqual({ ok: false, error: 'chat_not_found' });
    expect(await scheduleMessage({ chatId: 'c@g.us', text: '  ', scheduledTime: soon() })).toEqual({ ok: false, error: 'schedule_invalid' });
  });
});

test('pending messages are read with their text and time, and one is canceled', () => withPage(async () => {
  const when = soon();
  await scheduleMessage({ chatId: 'c@g.us', text: 'oi', scheduledTime: when });
  expect(await readScheduledMessages({ chatId: 'c@g.us' })).toEqual({
    ok: true, items: [{ id: MSG, text: 'oi', scheduledTime: when, status: 'pending' }],
  });
  expect(await unscheduleMessage({ chatId: 'c@g.us', messageId: 'true_1@lid_NOPE' })).toEqual({ ok: false, error: 'schedule_not_found' });
  expect(await unscheduleMessage({ chatId: 'c@g.us', messageId: MSG })).toEqual({ ok: true });
  expect(calls).toContainEqual(['unschedule', MSG]);
  expect(await readScheduledMessages({ chatId: 'c@g.us' })).toEqual({ ok: true, items: [] });
}));

test('a body is checked before the page is touched', () => {
  expect(scheduleFields({ phone: '1@g.us', message: 'oi', scheduledTime: 1800000000 }))
    .toEqual({ chatId: '1@g.us', text: 'oi', scheduledTime: 1800000000 });
  expect(scheduleFields({ phone: 'nope', message: 'oi', scheduledTime: 1800000000 })).toBeNull();
  expect(scheduleFields({ phone: '1@g.us', message: ' ', scheduledTime: 1800000000 })).toBeNull();
  expect(scheduleFields({ phone: '1@g.us', message: 'oi', scheduledTime: 1.5 })).toBeNull();
});
