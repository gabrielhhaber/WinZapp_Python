// A call that comes in during another one (WPPConnect).
//
// WhatsApp Web's voice engine holds one call. The offer of a second one is kept
// here, before the engine sees it, and handed over when the first call is over:
// from then on it is an ordinary call that rings. The caller hears it ring all the
// while, because WhatsApp Web sends the receipt of an offer before this point
// (WAWebHandleVoipCall, read on 2026-12-30). The client shows it as a call that
// waits (client/main_window/call_waiting.py).
//
// Only a call in progress makes another one wait. One that arrives while another
// still rings, or while one waits already, goes to the engine as it always did.

/** Runs in the page. False: a module it needs is not loaded yet. */
export function installCallWaitingInPage(): boolean {
  const win = window as any;
  const LIMIT_MS = 90000;       // how long WhatsApp lets a call ring at most
  const FREE_MS = 250;          // the engine is still putting the last call away
  const LATER_MAX = 60;
  const requireWa = (name: string): any => {
    try { return typeof win.require === 'function' ? win.require(name) : null; } catch (_) { return null; }
  };
  if (!win.__winzappCallWaiting) {
    let held: any = null;       // the one call that waits
    let handedOver = '';        // the last one the engine was given
    let last = '';              // the last one that ended while it waited
    const calls = () => requireWa('WAWebCallCollection');
    const localState = (): number =>
      Number(requireWa('WAWebVoipLocalCallStateStore')?.getLocalCallState?.() ?? 0);
    const isOver = (state: number): boolean =>
      requireWa('WAWebVoipCallStateUtils')?.isCallTerminal?.(state) ?? [0, 7, 13].includes(state);
    // CallState: 3 and 8 ring here, 10 is the preview of a call link, 15 is screening
    const inProgress = (): boolean =>
      !isOver(localState()) && ![3, 8, 10, 15].includes(localState());
    const typeOf = (name: string) => requireWa('WAWebVoipSignalingEnums')?.TYPE?.[name];
    const text = (value: any): string => String(value?._serialized || value?.toString?.() || '');
    const userOf = (wid: any): string => {
      try { return text(requireWa('WAWebWidFactory').asUserWidOrThrow(wid)); } catch (_) { /* not a user */ }
      return text(wid).replace(/:\d+@/, '@');
    };
    const tellClient = (event: string, state: string, call: any) => {
      const offer = call.offer;
      const group = text(offer.group_jid);
      win.__winzappOnIncomingCall?.(event, state, userOf(offer.peer_jid), call.id,
        !!offer.isVideoCall, !!group, group, Number(offer.t) || 0,
        Math.floor(Date.now() / 1000), true);
    };
    // The engine writes the call log of the calls it knows; this one it never saw.
    const writeLog = (call: any, outcome: string) => {
      try {
        const offer = call.offer;
        const group = offer.group_jid ? { isGroup: true, groupJid: offer.group_jid } : { isGroup: false };
        Promise.resolve(requireWa('WAWebVoipActionWriteCallLogOfferNotice').generateCallLogOfferNotice({
          callCreatorWid: offer.call_creator, offerTime: offer.t, isVideo: !!offer.isVideoCall,
          silenceReason: offer.silence_reason, callId: call.id, isOffline: false,
          callOutcome: requireWa('WAWebCallLogMsgData.flow').CallOutcome[outcome], ...group,
        })).catch(() => undefined);
      } catch (_) { /* the phone still has the record */ }
    };
    const drop = (state: string, outcome: string) => {
      const call = held;
      held = null;
      last = call.id;
      writeLog(call, outcome);
      tellClient('ended', state, call);
    };
    const handOver = async () => {
      const call = held;
      call.leaving = true;      // what comes from now on is still queued behind it
      handedOver = call.id;
      try {
        await call.deliver();
        while (call.later.length) {
          try { await call.later.shift()(); } catch (_) { /* the next one may still help */ }
        }
        held = null;
      } catch (_) {
        drop('FAILED', 'Missed');
      }
    };
    const waiting = {
      /** An offer, before the engine. True: it is kept here. */
      offered: (offer: any, deliver: () => Promise<any>): boolean => {
        const id = String(offer?.call_id || '');
        if (!id || offer.type !== typeOf('OFFER')) return false;
        if (held?.id === id) {
          if (held.leaving) held.later.push(deliver);
          else Object.assign(held, { offer, deliver });         // sent again
          return true;
        }
        const engineCall = String(requireWa('WAWebVoipLocalCallStateStore')?.getLocalCallId?.() || '');
        if (held || !inProgress() || engineCall === id
            || offer.is_offline === true || offer.is_call_ended === true
            || offer.silence_reason != null || Number(offer.e) >= 30000) return false;
        held = { id, offer, deliver, later: [], at: Date.now(), freeSince: 0, leaving: false };
        tellClient('offer', 'INCOMING_RING', held);
        return true;
      },
      /** Any other message of a call. True: it is dealt with here. */
      message: (msg: any, node: any, deliver: () => Promise<any>): boolean => {
        if (!held || String(msg?.call_id || '') !== held.id) return false;
        if (msg.type === typeOf('TERMINATE') && !held.leaving) {
          const reason = String(node?.maybeAttrString?.('reason') || '');
          if (reason === 'accepted_elsewhere') drop('HANDLED_REMOTELY', 'AcceptedElsewhere');
          else if (reason === 'rejected_elsewhere') drop('REJECTED', 'Rejected');
          else drop('NOT_ANSWERED', 'Missed');
        } else if (held.later.length < LATER_MAX) {
          held.later.push(deliver);
        }
        return true;
      },
      /** From the poll of the call state, several times a second. */
      tick: () => {
        const active = handedOver || held ? calls()?.activeCall : null;
        if (handedOver && text(active?.id) === handedOver) handedOver = '';     // it rings there
        if (!held || held.leaving) return;
        const now = Date.now();
        if (now - held.at >= LIMIT_MS) {
          drop('NOT_ANSWERED', 'Missed');
        } else if (!isOver(localState()) || (active && !isOver(Number(active.getState?.() ?? 0)))) {
          held.freeSince = 0;
        } else if (!held.freeSince) {
          held.freeSince = now;
        } else if (now - held.freeSince >= FREE_MS) {
          handOver();
        }
      },
      /** Before answering: waits until the engine has a call that waited here. */
      ready: async (callId: string, timeoutMs = 8000): Promise<void> => {
        const id = String(callId || '');
        if (!id || (held?.id !== id && handedOver !== id && last !== id)) return;
        const until = Date.now() + timeoutMs;
        while (Date.now() < until) {
          if (last === id) throw new Error('The call that was waiting is over');
          if (held?.id !== id && text(calls()?.activeCall?.id) === id) return;
          waiting.tick();
          await new Promise((resolve) => win.setTimeout(resolve, 100));
        }
        throw new Error('The call that was waiting did not reach the call engine');
      },
      /** Declines a call that waits here. False: it does not, the engine has it. */
      decline: (callId: string): boolean => {
        if (!held || held.leaving || held.id !== String(callId || '')) return false;
        const { wap, generateId, CUSTOM_STRING } = requireWa('WAWap');
        const { JID } = requireWa('WAWebCommsWapMd');
        const { offer, id } = held;
        // the same message the engine sends for a call the user declines
        requireWa('WADeprecatedSendIq').deprecatedCastStanza(
          wap('call', { to: JID(offer.peer_jid), id: generateId() },
            wap('reject', { 'call-id': CUSTOM_STRING(id), 'call-creator': JID(offer.call_creator), count: '0' })));
        const call = held;
        held = null;
        last = id;
        writeLog(call, 'Rejected');
        return true;
      },
    };
    win.__winzappCallWaiting = waiting;
  }
  const waiting = win.__winzappCallWaiting;
  const wrap = (module: string, name: string, make: (deliver: any, args: any[]) => any): boolean => {
    const found = requireWa(module);
    const original = found?.[name];
    if (typeof original !== 'function') return false;
    if (original.__winzappCallWaiting) return true;
    const wrapped = function (this: any, ...args: any[]) {
      const deliver = () => original.apply(this, args);
      let kept: any;
      try { kept = make(deliver, args); } catch (_) { /* never in the way of a call */ }
      return kept === undefined ? deliver() : kept;
    };
    Object.assign(wrapped, original);         // the marks of the other patches stay
    (wrapped as any).__winzappCallWaiting = true;
    found[name] = wrapped;
    return true;
  };
  const kept = (is: boolean, answer: any) => (is ? Promise.resolve(answer) : undefined);
  const messages = 'WAWebVoipHandleIncomingSignalingMessage';
  // The offer last: nothing waits before what follows it can wait too.
  return wrap(messages, 'handleVoipIncomingSignalingMessage', (deliver, [msg, node]) =>
    kept(waiting.message(msg, node, deliver), null))
    && wrap(messages, 'handleVoipIncomingEncRekey', (deliver, [msg, node]) =>
      kept(waiting.message(msg, node, deliver), { retryCount: 0, shouldRetry: false }))
    && wrap('WAWebHandleVoipCallOffer', 'handleVoipCallOffer', (deliver, [offer]) =>
      kept(waiting.offered(offer, deliver), null));
}
