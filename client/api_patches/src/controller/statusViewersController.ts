import type { Request, Response } from 'express';

// Who viewed one of the account's own posted statuses: the list WhatsApp's
// own apps show under the status player ("Viewed by ..."), each with when.
//
// WPP (wa-js) exposes a ready wrapper for posting and deleting a status
// (statusController.ts, statusDeleteController.ts), but no "who viewed this"
// query — the status player itself is answered by the same mechanism a
// chat message's own "Message info" panel uses for a group's per-recipient
// deliveries/reads: WAWebMsgInfoAction.queryMsgInfo(msg), an IQ the client
// sends and WhatsApp answers with { reads: [...], deliveries: [...] } one
// entry per recipient. That module, like WAWebRevokeStatusAction in
// statusDeleteController.ts, belongs to a lazily loaded part of WhatsApp
// Web's bundle, so it is reached the same way: wa-js's own wrapper first,
// then the native action via require(), loading it through the Bootloader
// when neither is there yet.
//
// NOT independently confirmed against a live session (no CDP target was
// available while writing this): the module name, its queryMsgInfo export
// and the { reads, deliveries } shape all come from how WhatsApp Web's
// group "Message info" panel is known to work, not from reading this
// account's own StatusV3 message model. If a live check
// (docs/reference/live-inspection.md) shows this guess wrong, every failure
// here returns 'unavailable' rather than throwing, so the Python side
// already has a defined "not available on this build" outcome to show
// instead of a crash.
export async function getStatusViewers({ statusId }: { statusId: string }): Promise<any> {
  const root = globalThis as any;
  if (typeof statusId !== 'string' || !/^[A-Za-z0-9]{6,80}$/.test(statusId)) {
    return { ok: false, code: 'invalid_request' };
  }
  const wpp = root.WPP;
  const load = (name: string) => {
    try {
      return typeof root.require === 'function' ? root.require(name) : undefined;
    } catch (_) {
      return undefined;
    }
  };
  let mine: any;
  try {
    mine = await wpp?.status?.getMyStatus?.();
  } catch (_) {
    mine = null;
  }
  if (!mine) return { ok: false, code: 'unavailable' };

  const findIt = () => {
    let msgs: any[] = [];
    try {
      msgs = (typeof mine.getAllMsgs === 'function' ? mine.getAllMsgs() : mine.msgs?.getModelsArray?.()) || [];
    } catch (_) {
      msgs = [];
    }
    return msgs.find((m: any) => m?.id?.id === statusId);
  };
  let found = findIt();
  if (!found && typeof mine.loadMore === 'function') {
    // The status being asked about may be earlier than what is loaded —
    // same pagination statusController.ts/statusDeleteController.ts do
    // before giving up on a status id.
    for (let i = 0; i < 40 && !mine.noEarlierMsgs; i++) {
      const before = mine.msgsLength ?? mine.msgs?.length ?? 0;
      try {
        await mine.loadMore();
      } catch (_) {
        break;
      }
      const after = mine.msgsLength ?? mine.msgs?.length ?? 0;
      if (after <= before && !mine.isLoading) break;
    }
    found = findIt();
  }
  if (!found) return { ok: false, code: 'not_found' };
  // Only the account's own statuses have a viewer list at all.
  if (found?.id?.fromMe !== true) return { ok: false, code: 'not_found' };

  const resolveQuery = () => {
    const viaWpp = wpp?.whatsapp?.functions?.queryMsgInfo;
    if (typeof viaWpp === 'function') return viaWpp;
    const native = load('WAWebMsgInfoAction')?.queryMsgInfo;
    return typeof native === 'function' ? native : null;
  };
  let queryMsgInfo = resolveQuery();
  if (!queryMsgInfo) {
    const module = load('Bootloader');
    const bootloader = module?.default || module;
    if (typeof bootloader?.loadModules === 'function') {
      try {
        await new Promise<void>((done, fail) => {
          const timer = setTimeout(() => fail(new Error('unavailable')), 15000);
          bootloader.loadModules(['WAWebMsgInfoAction'],
            () => { clearTimeout(timer); done(); }, 'WinZapp');
        });
      } catch (_) {
        // Answered below: the action is still missing.
      }
      queryMsgInfo = resolveQuery();
    }
  }
  if (!queryMsgInfo) return { ok: false, code: 'unavailable' };

  let info: any;
  try {
    info = await queryMsgInfo(found);
  } catch (_) {
    return { ok: false, code: 'unavailable' };
  }
  const reads = Array.isArray(info?.reads) ? info.reads : [];
  const viewers = reads
    .map((entry: any) => ({
      jid: entry?.userJid?.toString?.() || entry?.userJid?._serialized
        || entry?.id?.toString?.() || entry?.id?._serialized || '',
      t: Number(entry?.t) || 0,
    }))
    .filter((v: any) => v.jid);
  return { ok: true, viewers };
}

const FAILURE_STATUS: Record<string, number> = {
  invalid_request: 400,
  not_found: 404,
};

export async function statusViewers(req: Request, res: Response) {
  try {
    const page: any = (req.client as any)?.page;
    if (!page || page.isClosed?.()) throw new Error('unavailable');
    const result = await page.evaluate(getStatusViewers, { statusId: req.params.statusId });
    if (result?.ok === true) {
      return res.status(200).json({ status: 'success', response: result.viewers });
    }
    const code = typeof result?.code === 'string' ? result.code : 'unavailable';
    return res.status(FAILURE_STATUS[code] || 502).json({ status: 'error', code });
  } catch (_) {
    // Never the native error: it can carry status text and ids.
    return res.status(502).json({ status: 'error', code: 'unavailable' });
  }
}
