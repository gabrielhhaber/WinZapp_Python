// Why a call ended, for what the client says ("declined the call", "did not
// answer", "answered on another device": client/core/call_end_words.py).
//
// WhatsApp Web's own call state cannot tell: every end is CallStateEnding (13)
// or None (0), and only a call answered elsewhere may have a state of its own
// (7). The reason goes to WhatsApp Web's call log instead, and is read where it
// is written (over CDP on 2026-12-30, 2.3000.1061079212):
//   - WAWebVoipActionWriteCallLogEventCallEnding gets the engine's CallEnding
//     event, with `result` (CallLogResult) and `connectTime` (seconds talked);
//   - WAWebVoipActionWriteCallLogEventCallMissed gets a received call that was
//     not taken here, with `CallTermReason`;
//   - the call model has `peerBusy` while WhatsApp Web plays the busy tone,
//     before it ends the call itself. The model clears it at the end.
// Both events come beside the state, before or after it, so an end whose reason
// is not known yet waits for it for a moment (WAIT_MS).
//
// The answers are the states the Neonize bridge sends (neonize_bridge/
// call_media.py, end_state and end_reason), so the client has one rule for both.

/** Runs inside the page; serialized by Puppeteer, so self-contained. Safe to
 * run again: it only adds what is missing. */
export function installCallEndReasonsInPage(): boolean {
  const win = window as any;
  const KEPT = 200;
  const WAIT_MS = 750;
  const EVERY_MS = 75;
  const SETTLED_MS = 5000;
  if (!win.__winzappCallEnds) {
    // call id -> how it ended; the oldest go first
    const known = new Map<string, { state: string; reason: string; at: number }>();
    const note = (callId: any, state: string, reason = '') => {
      const id = String(callId || '');
      if (!id) return;
      known.delete(id);
      known.set(id, { state, reason, at: Date.now() });
      while (known.size > KEPT) known.delete(known.keys().next().value as string);
    };
    const talked = new Set([5, 8]);         // Connected, ConnectedLonely
    const ends = {
      /** The engine's CallEnding event (CallLogResult). */
      ending: (data: any) => {
        const result = Number(data?.result);
        const connected = talked.has(result) || Number(data?.connectTime) > 0;
        const failed = result === 7 || (result === 3 && connected);
        // busy, and accepted or declined elsewhere, say more than this one can
        const before = known.get(String(data?.callId || ''));
        let state = 'ENDED';
        if (failed) state = 'FAILED';
        else if (connected) state = 'ENDED';
        else if (before && before.state !== 'ENDED' && before.state !== 'NOT_ANSWERED') return;
        else if (result === 4) state = 'REJECTED';
        else if (result === 6 || result === 9) state = 'HANDLED_REMOTELY';
        else if (result === 2 || result === 3) state = 'NOT_ANSWERED';
        note(data?.callId, state);
      },
      /** The engine's CallMissed event (CALL_TERM_REASON). */
      missed: (data: any) => {
        const reason = Number(data?.CallTermReason);
        const id = String(data?.CallId || '');
        if (reason === 14 || reason === 34) note(id, 'HANDLED_REMOTELY');
        else if (reason === 15) note(id, 'REJECTED');
        else if (!known.has(id)) note(id, 'NOT_ANSWERED');
      },
      /** The call held now, at every look at it. */
      seen: (callId: any, call: any, state: string) => {
        const id = String(callId || '');
        if (call?.peerBusy === true) note(id, 'REJECTED', 'busy');
        // On again (a group call joined back keeps its id): a later end is its
        // own. Not at once: the reason can come just before the state changes.
        else if (state === 'ACTIVE' && Date.now() - (known.get(id)?.at ?? Date.now()) > SETTLED_MS) {
          known.delete(id);
        }
      },
      /** Hands over the state to send, and the reason that goes with it. Only a
       * plain end is looked up, and only it can wait. */
      tell: (callId: any, state: string, send: (state: string, reason: string) => void) => {
        const id = String(callId || '');
        if (!id || state !== 'ENDED') {
          send(state, '');
          return;
        }
        const until = Date.now() + WAIT_MS;
        const look = () => {
          const end = known.get(id);
          if (end) send(end.state, end.reason);
          else if (Date.now() >= until) send(state, '');
          else win.setTimeout(look, EVERY_MS);
        };
        look();
      },
    };
    win.__winzappCallEnds = ends;
  }
  const watch = (module: string, name: string, tell: (data: any) => void): boolean => {
    let found: any = null;
    try { found = typeof win.require === 'function' ? win.require(module) : null; } catch (_) { /* not loaded yet */ }
    const original = found?.[name];
    if (typeof original !== 'function') return false;
    if (original.__winzappCallEnds) return true;
    const wrapped = function (this: any, data: any, ...rest: any[]) {
      try { tell(data); } catch (_) { /* never in the way of the call log */ }
      return original.call(this, data, ...rest);
    };
    // the marks of the other patches on the same function stay
    Object.assign(wrapped, original);
    (wrapped as any).__winzappCallEnds = true;
    found[name] = wrapped;
    return true;
  };
  const ending = watch('WAWebVoipActionWriteCallLogEventCallEnding',
    'generateCallLogFromNativeCallEndingEvent', win.__winzappCallEnds.ending);
  const missed = watch('WAWebVoipActionWriteCallLogEventCallMissed',
    'generateCallLogFromEventCallMissed', win.__winzappCallEnds.missed);
  return ending && missed;
}

// page -> the install under way; a later one (a reload) replaces it
const rounds = new WeakMap<object, number>();

/** Installs it now and on every page load. The modules come with WhatsApp Web's
 * VoIP code, some time after the login, so it goes on trying. */
export function installCallEndReasons(client: any, logger: any) {
  const page = client?.page;
  if (!page) return;
  const known = rounds.has(page);           // wired again by a reconnection
  const start = () => {
    const mine = (rounds.get(page) || 0) + 1;
    rounds.set(page, mine);
    const install = (attempt: number) => {
      if (rounds.get(page) !== mine || page.isClosed?.()) return;
      page.evaluate(installCallEndReasonsInPage)
        .then((installed: boolean) => {
          if (installed) logger?.info?.(`[${client.session}] call end reasons installed`);
          else setTimeout(() => install(attempt + 1), attempt < 60 ? 1000 : 15000);
        })
        .catch((e: any) => {
          // A navigation destroys the context; the load that follows starts over.
          logger?.warn?.(`[callEndReason] install failed: ${e?.message || e}`);
        });
    };
    install(0);
  };
  if (!known) page.on('load', start);
  start();
}
