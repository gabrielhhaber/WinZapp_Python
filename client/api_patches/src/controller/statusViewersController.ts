import type { Request, Response } from 'express';

// Who viewed one of the account's own posted statuses: the list WhatsApp's
// own apps show under the status player ("Viewed by ..."), each with when.
//
// WPP (wa-js) exposes a ready wrapper for posting and deleting a status
// (statusController.ts, statusDeleteController.ts), but no "who viewed this"
// query. The status player and a chat message's own "Message info" panel both
// use WAWebMsgInfoCollection.MsgInfoCollection.find(key), which gets its data
// from WAWebApiMessageInfoStore.queryMsgInfo(key), asked here directly. It answers
// { read, delivery, played, readRemaining, deliveryRemaining, playedRemaining }:
// `read` has one { id, t } per viewer (who, and when in seconds), this account
// left out. It reads the receipts this device keeps in the page's own storage,
// so nothing is asked of the server (page source of 2.3000.1060814934, 2026-12-26).
//
// `key` is the message's MsgKey (msg.id), NOT the message model: the model has
// no top-level `.remote`, and the store throws on `key.remote.isGroup()`.
// Confirmed live over CDP against a real posted status (PR 1408):
// queryMsgInfo(msg.id) resolved with real `read` entries, queryMsgInfo(msg)
// threw every time. The module was already loaded there; the Bootloader
// fallback below is for a page where it is not yet.
//
// A status nobody saw still has `read: []`. An answer without that array is one
// this code does not know, so it is 'unavailable', never an empty list, which
// would say that nobody saw the status.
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
    const native = load('WAWebApiMessageInfoStore')?.queryMsgInfo;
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
          bootloader.loadModules(['WAWebApiMessageInfoStore'],
            () => { clearTimeout(timer); done(); }, 'WinZapp');
        });
      } catch (_) {
        // Answered below: the store is still missing.
      }
      queryMsgInfo = resolveQuery();
    }
  }
  if (!queryMsgInfo) return { ok: false, code: 'unavailable' };

  let info: any;
  try {
    info = await queryMsgInfo(found.id);
  } catch (_) {
    return { ok: false, code: 'unavailable' };
  }
  if (!Array.isArray(info?.read)) return { ok: false, code: 'unavailable' };
  const viewers = info.read
    .map((entry: any) => ({ jid: entry?.id?.toString?.() || '', t: Number(entry?.t) || 0 }))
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
