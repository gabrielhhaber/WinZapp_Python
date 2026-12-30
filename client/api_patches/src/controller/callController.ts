/*
 * WinZapp call-control endpoints.
 *
 * WhatsApp Web owns signaling and encryption inside Chromium. WinZapp owns the
 * accessible desktop UI and the Python microphone/speaker pipeline. These
 * endpoints expose the WA-JS call functions WPPConnect Server does not expose
 * yet, while activating the injected media bridge before a call asks for audio.
 */
import { Request, Response } from 'express';
import { installVoipInitPolicyInPage } from '../util/voipInitPolicy';
import { installGroupCallRuntimeInPage } from '../util/groupCallRuntime';
import { installCallLinkRuntimeInPage } from '../util/callLinkRuntime';

import {
  ensureCallMediaBridge,
  setCallMediaBridgeActive,
  warmCallVoipRuntime,
} from '../util/callMediaBridge';

type CallActionPayload = {
  callId?: string;
  to?: string;
  groupJid?: string;
  chatJid?: string;
  isVideo?: boolean;
  muted?: boolean;
  participants?: string[];
};

function getWhatsappPage(req: Request): any {
  const client = req.client as any;
  const page = client?.waPage || client?.page;
  if (!page || typeof page.evaluate !== 'function') {
    throw new Error('WhatsApp page is not available for call control');
  }
  return page;
}

async function evaluateWppCall(req: Request, action: string, payload: CallActionPayload = {}) {
  const page = getWhatsappPage(req);
  const logger = (req as any).logger;
  const session = String((req.client as any)?.session || 'unknown');
  if (action === 'group-invite') {
    // Into the call this device is already in: VoIP is up, nothing to warm.
    await page.evaluate(installGroupCallRuntimeInPage);
    return page.evaluate((invitePayload: any) =>
      (window as any).__winzappGroupCallRuntime.invite(invitePayload), payload);
  }
  if (action === 'group-ongoing' || action === 'ongoing-list' || action === 'participants' || action === 'group-join-check') {
    // Discovery must not initialize VoIP or acquire devices every timer tick.
    await page.evaluate(installGroupCallRuntimeInPage);
    return page.evaluate(({ action, payload }) => {
      const runtime = (window as any).__winzappGroupCallRuntime;
      if (action === 'ongoing-list') return runtime.list();
      if (action === 'participants') return runtime.participants(payload.callId);
      return action === 'group-ongoing' ? runtime.ongoing(payload.groupJid) : runtime.check(payload);
    }, { action, payload });
  }
  // Session startup warms the lazy VoIP bundle in the background. Await it in
  // Node, before entering the browser context, so the browser callback never
  // tries to resolve a Node-side helper name.
  await warmCallVoipRuntime(req.client, logger);
  await page.evaluate(installVoipInitPolicyInPage);
  if (action === 'group-join') {
    await page.evaluate(installGroupCallRuntimeInPage);
  }

  let result: any;
  try {
    result = await page.evaluate(
    async ({ action, payload }) => {
      const win = window as any;
      if (!win.WPP?.call) throw new Error('WPP.call is not available');

      const serializeId = (value: any): string => {
        if (!value) return '';
        if (typeof value === 'string') return value;
        return String(value._serialized || value.id || value.toString?.() || value || '');
      };

      const callIdOf = (call: any): string => serializeId(call?.id);
      const peerJidOf = (call: any): string => serializeId(call?.peerJid || call?.sender || call?.from);
      const getCallStore = () => {
        try {
          const module = win.require?.('WAWebCallCollection');
          const nativeStore =
            module?.activeCall !== undefined ? module : module?.get?.() || module;
          if (nativeStore) return nativeStore;
        } catch (_) {}
        return win.WPP?.whatsapp?.CallStore || win.Store?.Call || null;
      };
      const sameCallId = (call: any, wanted: string): boolean => {
        if (!call || !wanted) return false;
        return callIdOf(call) === wanted || serializeId(call?.id?._serialized) === wanted;
      };

      const callStateOf = (call: any): string => {
        // getState() legitimately returns numeric 0 for the terminal/NONE
        // state. Preserve that value when inspecting call lifecycle.
        const rawValue =
          call?.getState?.() ?? call?.state ?? call?.get?.('state') ?? '';
        const raw = String(rawValue);
        const numericStates: Record<string, string> = {
          '0': 'NONE',
          '1': 'CALLING',
          '2': 'PREACCEPT_RECEIVED',
          '3': 'INCOMING_RING',
          '4': 'ACCEPT_SENT',
          '5': 'ACCEPT_RECEIVED',
          '6': 'ACTIVE',
          '7': 'HANDLED_REMOTELY',
          '8': 'INCOMING_RING',
          '9': 'REJOINING',
          '10': 'LINK',
          '11': 'CONNECTED_LONELY',
          '12': 'PRE_CALLING',
          '13': 'ENDED',
          '14': 'CALL_B_STARTING',
        };
        return numericStates[raw] || raw;
      };

      const isIncomingCall = (call: any): boolean => {
        const state = callStateOf(call);
        return (
          state === 'INCOMING_RING' ||
          state === 'ReceivedCall' ||
          state === 'ReceivedCallWithoutOffer' ||
          call?.isIncoming === true ||
          call?.direction === 'incoming'
        );
      };

      const isOutgoingOrLiveCall = (call: any): boolean => {
        const state = callStateOf(call);
        return (
          state === 'CALLING' ||
          state === 'PRE_CALLING' ||
          state === 'ACCEPT_SENT' ||
          state === 'ACCEPT_RECEIVED' ||
          state === 'ACTIVE' ||
          state === 'CALL_B_STARTING' ||
          call?.outgoing === true ||
          call?.isOutgoing === true ||
          call?.direction === 'outgoing'
        );
      };

      // Connected or reconnecting -- not ringing, not over. Unlike
      // isOutgoingOrLiveCall(), an outgoing call that has ENDED is not live.
      const CONNECTED_CALL_STATES = [
        'ACCEPT_SENT', 'ACCEPT_RECEIVED', 'ACTIVE', 'REJOINING', 'CONNECTED_LONELY',
      ];
      const isConnectedCall = (call: any): boolean =>
        !!call && CONNECTED_CALL_STATES.includes(callStateOf(call));

      const getModels = (store: any): any[] => {
        try {
          const models = store?.getModelsArray?.();
          if (Array.isArray(models)) return models;
        } catch (_) {}
        if (Array.isArray(store?.models)) return store.models;
        if (Array.isArray(store?._models)) return store._models;
        return [];
      };

      const findCall = (wanted = ''): any => {
        const store = getCallStore();
        const active = store?.activeCall;
        if (active && (!wanted || sameCallId(active, wanted))) return active;

        if (wanted && typeof store?.get === 'function') {
          try {
            const direct = store.get(wanted);
            if (direct) return direct;
          } catch (_) {}
        }

        const models = getModels(store);
        if (wanted) {
          const exact = models.find((call) => sameCallId(call, wanted));
          if (exact) return exact;
        }
        return (
          models.find((call) => isIncomingCall(call) || isOutgoingOrLiveCall(call)) ||
          null
        );
      };

      const summarizeCall = (call: any) => ({
        id: callIdOf(call),
        peerJid: peerJidOf(call),
        state: callStateOf(call),
        isVideo: !!call?.isVideo,
        endReason: String(call?.get?.('endReason') ?? call?.endReason ?? '').slice(0, 120),
        error: String(call?.get?.('error') ?? call?.error ?? '').slice(0, 120),
        outgoing: !!call?.outgoing,
      });

      const forgetIncomingCall = (callId: string) => {
        if (!callId) return;
        try {
          win.__winzappForgetIncomingCall?.(callId);
        } catch (_) {}
      };

      const delay = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

      const getNativeVoipStack = async (): Promise<any> => {
        const getter =
          win.WPP?.whatsapp?.functions?.getVoipStackInterface ||
          win.WPP?.whatsapp?.getVoipStackInterface;
        if (typeof getter !== 'function') return null;
        return getter();
      };

      const isVoipInitialized = (): boolean | undefined => {
        const conn =
          win.WPP?.whatsapp?.ConnStore || win.Store?.Conn || win.WPP?.whatsapp?.Conn;
        if (!conn || typeof conn.isVoipInitialized !== 'boolean') return undefined;
        return conn.isVoipInitialized;
      };

      const ensureVoipRuntimeReady = async (): Promise<any> => {
        // WA-JS' enableCallInterface flips the calling AB props, but it marks
        // itself enabled before its best-effort backend init. If that first
        // init races the lazy VoIP bundle, later calls never retry it. Retry
        // the actual backend initialization here before every call action.
        const enable = win.WPP?.call?.enableCallInterface;
        if (typeof enable === 'function') await enable();

        const functions = win.WPP?.whatsapp?.functions || {};
        const requireBackend =
          functions.requireVoipJsBackend ||
          win.WPP?.whatsapp?.requireVoipJsBackend;

        // WhatsApp's VoIP WebAssembly module can be instantiated once per page.
        // Asking the backend to initialise again while it is already up, or
        // while a first initialisation is still in flight (the session
        // warm-up, a second call action), makes it fail with "cannot load
        // module more than once per process". So: skip init when it is ready,
        // share one in-flight init per page, and once that error is seen stop
        // initialising; the loop below then keeps polling until the first load
        // reports ready.
        let lastError: any = null;
        for (let attempt = 0; attempt < 8; attempt += 1) {
          try {
            if (typeof requireBackend === 'function') {
              const backend = await requireBackend();
              const init =
                backend?.WAWebVoipInit?.initWAWebVoip ||
                backend?.initWAWebVoip;
              if (typeof init === 'function') {
                const initModule = backend?.WAWebVoipInit || backend;
                await win.__winzappInitializeVoip(initModule, 'winzapp_call_action', init);
                const initState = win.__winzappReadVoipInitState(initModule);
                if (initState.ready === false) {
                  throw new Error('WhatsApp VoIP initializer completed without becoming ready: '
                    + JSON.stringify(initState));
                }
              }
            }

            const stack = await getNativeVoipStack();
            if (stack && isVoipInitialized() !== false) return stack;
            lastError = stack
              ? new Error('WhatsApp VoIP connection initialization is pending')
              : new Error('VoIP stack interface is not available');
          } catch (error: any) {
            if (error?.winzappVoipFatal === true) throw error;
            lastError = error;
          }
          if (attempt < 7) await delay(180 * (attempt + 1));
        }

        const message = String(lastError?.message || lastError || 'unknown error');
        throw new Error(`WhatsApp VoIP initialization failed: ${message}`);
      };

      const isVoipInitError = (error: any): boolean =>
        String(error?.message || error || '').includes('without successful voipInit');

      const runNativeVoipAction = async (fn: (stack: any) => Promise<any>): Promise<any> => {
        let lastError: any = null;
        const maxAttempts = 8;
        for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
          const stack = await ensureVoipRuntimeReady();
          try {
            return await fn(stack);
          } catch (error) {
            lastError = error;
            if (!isVoipInitError(error) || attempt >= maxAttempts - 1) throw error;
            // The interface object can exist before its worker-side RPC has
            // completed voipInit. Give that lazy backend a bounded window to
            // settle, then reacquire/reinitialize it on the next iteration.
            await delay(Math.min(1500, 300 * (attempt + 1)));
          }
        }
        throw lastError;
      };

      if (action === 'group-join') {
        await ensureVoipRuntimeReady();
        return win.__winzappGroupCallRuntime.join(payload);
      }

      if (action === 'accept') {
        const callId = String(payload.callId || '');
        // one that came in during the call that just ended (callWaiting.ts)
        await win.__winzappCallWaiting?.ready(callId);
        const call = findCall(callId);
        if (call) {
          const result = await runNativeVoipAction(async (voipStack: any) => {
            if (typeof voipStack?.acceptCall !== 'function') {
              throw new Error('Native VoIP acceptCall is not available');
            }
            await voipStack.acceptCall(true, call?.isVideo === true);
            return { handled: true, via: 'native-voip', call: summarizeCall(call) };
          });
          forgetIncomingCall(callId || callIdOf(call));
          return result;
        }
        const result = await win.WPP.call.accept(callId || undefined);
        forgetIncomingCall(callId);
        return result;
      }

      if (action === 'reject') {
        const callId = String(payload.callId || '');
        await win.__winzappCallWaiting?.ready(callId);
        const call = findCall(callId);
        if (call) {
          const result = await runNativeVoipAction(async (voipStack: any) => {
            // WhatsApp Web replaced rejectCall() with one that takes the reason
            // (seen live on 2026-12-30): 2 is EndCallReason.Self, "the user did".
            const withReason = typeof voipStack?.rejectCallWithEndReason === 'function';
            if (!withReason && typeof voipStack?.rejectCall !== 'function') {
              throw new Error('Native VoIP rejectCall is not available');
            }
            call.userEndedCall = true;
            if (withReason) await voipStack.rejectCallWithEndReason(2);
            else await voipStack.rejectCall();
            return { handled: true, via: 'native-voip', call: summarizeCall(call) };
          });
          forgetIncomingCall(callId || callIdOf(call));
          return result;
        }
        const reject = win.WPP.call.rejectCall || win.WPP.call.reject;
        if (typeof reject !== 'function') throw new Error('WPP.call.reject is not available');
        const result = await reject(callId || undefined);
        forgetIncomingCall(callId);
        return result;
      }

      if (action === 'end') {
        const requestedCallId = String(payload.callId || '');
        const call = findCall(requestedCallId);
        const handledCallId = requestedCallId || callIdOf(call);
        // endCall() ends whatever the engine holds. When the call named is already over
        // and the one that waited took its place (callWaiting.ts), that is the wrong one.
        const isAnother = () => {
          const active = getCallStore()?.activeCall;
          return !!requestedCallId && (win.__winzappCallWaiting?.gaveWay?.(requestedCallId) === true
            || (!!active && !sameCallId(active, requestedCallId) && callStateOf(active) === 'INCOMING_RING'));
        };
        const result = await runNativeVoipAction(async (voipStack: any) => {
          if (isAnother()) return { handled: false, via: 'already-over' };
          if (typeof voipStack?.endCall === 'function') {
            if (call) call.userEndedCall = true;
            await voipStack.endCall(2, true);
            return { handled: true, via: 'native-voip', call: call ? summarizeCall(call) : null };
          }
          return win.WPP.call.end();
        });
        forgetIncomingCall(handledCallId);
        return result;
      }

      // The microphone button of WhatsApp Web: the others see it, and the engine
      // sends no sound while it is muted.
      if (action === 'mute') {
        const muted = payload.muted === true;
        // one that the client gave up on must not come after the next
        const mine = (win.__winzappMuteRequests || 0) + 1;
        win.__winzappMuteRequests = mine;
        const isIt = () => {
          const active = getCallStore()?.activeCall;
          return sameCallId(active, String(payload.callId || '')) && isConnectedCall(active);
        };
        if (!isIt()) throw new Error('This call is not in progress');
        return runNativeVoipAction(async (voipStack: any) => {
          // the runtime check above can take seconds, and the call can change
          if (!isIt()) throw new Error('This call is not in progress');
          if (win.__winzappMuteRequests !== mine) throw new Error('The microphone was changed again');
          if (typeof voipStack?.setCallMute !== 'function') {
            throw new Error('Native VoIP setCallMute is not available');
          }
          const status = Number(await voipStack.setCallMute(muted));
          if (status !== 0) throw new Error(`setCallMute failed with status ${status}`);
          return { handled: true, via: 'native-voip', muted };
        });
      }

      // Turn the ongoing voice call into a video call, exactly as WhatsApp's
      // own camera button does in an audio call ("A/V switch":
      // requestVideoUpgrade(), arity 0, resolves 0 on success). The call
      // keeps its CallModel and its id; only isVideo flips once the engine
      // reports the media change.
      if (action === 'upgrade-video') {
        const call = getCallStore()?.activeCall;
        if (!isConnectedCall(call)) {
          throw new Error('There is no ongoing call to upgrade to video');
        }
        if (call.isVideo === true) {
          return { handled: true, alreadyVideo: true, call: summarizeCall(call) };
        }
        // WhatsApp Web's camera button (useWAWebVoipCallHandlers) takes the A/V
        // switch only while the call's own video state is "inactive for the call
        // mode"; in every other case, a call link's or a group call's among them,
        // it turns the camera on with setCallVideoMute(false). The switch there
        // is refused locally with status 670028 (live, 2026-11-21).
        let useSwitch = true;
        try {
          const inactive = win.require?.('WAWebVoipVideoStateUtils')?.isVideoStateInactiveForCallMode;
          // Only a known video state that is not inactive leaves the switch: an unknown one
          // (undefined) keeps what 1:1 calls always did.
          if (typeof inactive === 'function' && call.selfVideoState !== undefined) {
            useSwitch = inactive(call.selfVideoState) === true;
          }
        } catch (_) {}
        return runNativeVoipAction(async (voipStack: any) => {
          if (!useSwitch) {
            if (typeof voipStack?.setCallVideoMute !== 'function') {
              throw new Error('Native VoIP setCallVideoMute is not available');
            }
            const status = Number(await voipStack.setCallVideoMute(false));
            if (status !== 0) {
              throw new Error(`setCallVideoMute failed with status ${status}`);
            }
            return { handled: true, via: 'native-voip', call: summarizeCall(call) };
          }
          if (typeof voipStack?.requestVideoUpgrade !== 'function') {
            throw new Error('Native VoIP requestVideoUpgrade is not available');
          }
          const status = Number(await voipStack.requestVideoUpgrade());
          if (status !== 0) {
            throw new Error(`requestVideoUpgrade failed with status ${status}`);
          }
          return { handled: true, via: 'native-voip', call: summarizeCall(call) };
        });
      }

      // Is this exact call still going on? Asked before WinZapp announces an
      // end: a voice call upgraded to video keeps its id and stays ACTIVE,
      // yet WinZapp received a terminal event for it and hung the user out
      // of a call that was still running. Live means the page's activeCall
      // is that id in a connected state AND the engine does not say "no
      // call" or "ending" (getCallInfo(): '' once no call is ongoing).
      if (action === 'status') {
        const callId = String(payload.callId || '');
        // findCall(), not activeCall alone: WhatsApp briefly swaps activeCall
        // during internal transitions (the poll keeps a 5 s grace and a
        // findCall() fallback for exactly that), and an A/V switch is a
        // plausible one. Reading activeCall alone would answer "gone" in that
        // window and turn a spurious terminal event into a real hang-up.
        const found = callId ? findCall(callId) : null;
        const call = sameCallId(found, callId) ? found : null;
        const state = call ? callStateOf(call) : '';
        let engine = 'unknown';
        try {
          const stack = await getNativeVoipStack();
          const raw = await stack?.getCallInfo?.();
          if (raw === '' || raw === null) {
            engine = 'none';
          } else if (raw !== undefined) {
            let info: any = raw;
            if (typeof raw === 'string') {
              try { info = JSON.parse(raw); } catch (_) { info = null; }
            }
            engine = info?.call_ending === true ? 'ending' : 'ongoing';
          }
        } catch (_) {}
        const live =
          !!callId && sameCallId(call, callId) && isConnectedCall(call) &&
          engine !== 'none' && engine !== 'ending';
        return { live, state, engine, isVideo: !!call?.isVideo };
      }

      // WinZapp has told the user a call is over. If the page still holds
      // THAT call live, the user would be left inside it, the remote side
      // audible and nothing on screen to hang up with -- so end it for real.
      // Scoped to the id WinZapp ended, unlike 'end' (which hangs up whatever
      // the page holds): a late request must never kill a newer call.
      if (action === 'ensure-ended') {
        const callId = String(payload.callId || '');
        const call = getCallStore()?.activeCall;
        const stillLive =
          isConnectedCall(call) ||
          ['CALLING', 'PRE_CALLING', 'CALL_B_STARTING'].includes(callStateOf(call));
        if (!sameCallId(call, callId) || !stillLive) {
          return { handled: false, stillLive: false };
        }
        const summary = summarizeCall(call);
        let ended = false;
        await runNativeVoipAction(async (voipStack: any) => {
          // endCall() hangs up whatever the page holds, so the id is checked
          // again right before it: the runtime warm-up above can take
          // seconds, and a new call may have replaced this one meanwhile.
          const current = getCallStore()?.activeCall;
          if (!sameCallId(current, callId)) return;
          ended = true;
          call.userEndedCall = true;
          if (typeof voipStack?.endCall === 'function') {
            await voipStack.endCall(2, true);
          } else {
            await win.WPP.call.end();
          }
        });
        return { handled: ended, stillLive: ended, call: summary };
      }

      // WPP.call.offer() (wa-js 4.6.0) calls startWAWebVoipCall(peer, isVideo,
      // 8, 5) and stops there. Since WhatsApp Web 2.3000.1048x the sixth
      // argument carries the call's entry trust, and when it is missing the
      // trust defaults to "deep_link": WhatsApp asks "Start a WhatsApp call
      // with <name>?" in a confirmation popup and waits for it. Nobody can
      // answer that popup in the hidden page, so the offer never resolved,
      // Node's page.evaluate hung until the 75 s HTTP abort, and every attempt
      // left one more popup open (two were found over CDP, 2026-09-23). The
      // call is started by the user's own keystroke in WinZapp, which is
      // exactly what "user_gesture" means. The fallback only surfaces
      // wa-js' own error: WPP.call.offer needs the same function.
      //
      // wa-js 4.6.1 makes the same call natively (startWAWebVoipCall(peer,
      // isVideo, 8, 5, null, { entryTrust: 'user_gesture' }), then polls
      // CallStore for the call and returns it), so on 4.6.1 the fallback above
      // works too. This direct path stays the primary one regardless: it is
      // the one measured on a real account, it behaves the same on 4.6.0 and
      // 4.6.1 (an install that declined the reinstall prompt keeps the old
      // library under this code), and the offer loop below already does its
      // own CallStore tracking.
      const startOutgoingCall = async (to: string, isVideo: boolean): Promise<any> => {
        const start = win.WPP?.whatsapp?.functions?.startWAWebVoipCall;
        if (typeof start !== 'function') {
          return win.WPP.call.offer(to, { isVideo });
        }
        const exists = await win.WPP.contact.queryExists(to);
        if (!exists) throw new Error(`The contact ${to} does not exist on WhatsApp`);
        const peer = exists.lid || exists.wid;
        if (!peer?.isUser?.()) throw new Error(`The ${to} is not a user to call`);
        await start(peer, isVideo, 8, 5, undefined, { entryTrust: 'user_gesture' });
        return null;
      };

      // A group call has no single peer to dial. WhatsApp's own group-info
      // call buttons go through WAWebVoipStartCall.startWAWebVoipGroupCallFromChat
      // with the CALL_FROM_UI.GROUP_CHAT_INFO / LOBBY_ENTRY_POINT_TYPE.GROUP_CHAT_INFO
      // entry points: it preloads the group-call bundle, opens the lobby and
      // invites the group. The resulting call then lives in CallStore exactly
      // like a one-to-one one, which is why the polling below is shared.
      // Never hand-roll group signaling here.
      const startOutgoingGroupCall = async (
        groupJid: string,
        isVideo: boolean
      ): Promise<any> => {
        const requireWa = (name: string): any => {
          try {
            return win.require?.(name);
          } catch (_) {
            return null;
          }
        };
        const start =
          win.WPP?.whatsapp?.functions?.startWAWebVoipGroupCallFromChat ||
          requireWa('WAWebVoipStartCall')?.startWAWebVoipGroupCallFromChat;
        if (typeof start !== 'function') {
          throw new Error('startWAWebVoipGroupCallFromChat is not available');
        }
        const createWid = requireWa('WAWebWidFactory')?.createWid;
        const chats = requireWa('WAWebChatCollection')?.ChatCollection;
        if (typeof createWid !== 'function' || typeof chats?.get !== 'function') {
          throw new Error('WhatsApp chat collection is not available');
        }
        const chat = chats.get(createWid(groupJid));
        if (!chat || !chat.groupMetadata) {
          throw new Error(`The group ${groupJid} is not a callable group chat`);
        }
        const callFromUi =
          requireWa('WAWebWamEnumCallFromUi')?.CALL_FROM_UI?.GROUP_CHAT_INFO ?? 10;
        const lobbyEntryPoint =
          requireWa('WAWebWamEnumLobbyEntryPointType')?.LOBBY_ENTRY_POINT_TYPE
            ?.GROUP_CHAT_INFO ?? 11;
        await start(chat, isVideo, callFromUi, lobbyEntryPoint);
        return null;
      };

      // Current WhatsApp Web promotes the real ongoing call through
      // CallStore.activeCall. The value returned by the legacy collection
      // lookup may point at an older call model, so prefer a newly-active call
      // and only trust a direct return value when it is not stale.
      const waitForOfferedCall = async (
        place: () => Promise<any>,
        kind: string
      ): Promise<any> => {
        let call: any = null;
        const storeBeforeOffer = getCallStore();
        const preexistingIds = new Set(
          getModels(storeBeforeOffer).map((model) => callIdOf(model)).filter(Boolean)
        );
        const previousActiveId = callIdOf(storeBeforeOffer?.activeCall);

        for (let attempt = 0; attempt < 3 && !call; attempt += 1) {
          await ensureVoipRuntimeReady();
          const offered = await place();

          for (let waitAttempt = 0; waitAttempt < 50 && !call; waitAttempt += 1) {
            const store = getCallStore();
            const active = store?.activeCall;
            const activeId = callIdOf(active);
            if (
              active &&
              isOutgoingOrLiveCall(active) &&
              (!previousActiveId || activeId !== previousActiveId)
            ) {
              call = active;
              break;
            }

            const offeredId = callIdOf(offered);
            if (offered && offeredId && !preexistingIds.has(offeredId)) {
              call = offered;
              break;
            }

            const freshModel = getModels(store).find((model) => {
              const modelId = callIdOf(model);
              return !!modelId && !preexistingIds.has(modelId) && isOutgoingOrLiveCall(model);
            });
            if (freshModel) {
              call = freshModel;
              break;
            }
            await delay(100);
          }
          if (!call && attempt < 2) await delay(300 * (attempt + 1));
        }
        if (!call) throw new Error(`WhatsApp did not create ${kind} call model`);
        return call;
      };

      if (action === 'offer') {
        const call = await waitForOfferedCall(
          () => startOutgoingCall(String(payload.to), !!payload.isVideo),
          'an outgoing'
        );
        return summarizeCall(call);
      }

      if (action === 'group-offer') {
        const call = await waitForOfferedCall(
          () => startOutgoingGroupCall(String(payload.groupJid), !!payload.isVideo),
          'an outgoing group'
        );
        return summarizeCall(call);
      }

      throw new Error(`Unsupported call action: ${action}`);
    },
    { action, payload }
    );
  } catch (error: any) {
    throw error;
  }

  return result;
}

function ok(res: Response, response: any) {
  res.status(200).json({ status: 'success', response });
}

function fail(req: Request, res: Response, action: string, error: unknown) {
  req.logger.error(error);
  const message = error instanceof Error ? error.message : String(error);
  res.status(500).json({ status: 'error', message: `Error on ${action}`, error: message });
}

async function installAudioBridge(req: Request): Promise<boolean> {
  const client = req.client as any;
  const installed = await ensureCallMediaBridge(client, req.io, req.logger);
  if (!installed) throw new Error('WinZapp call media bridge is not available');
  return true;
}

async function prepareAudioBridge(req: Request): Promise<boolean> {
  await installAudioBridge(req);
  const enabled = await setCallMediaBridgeActive(req.client as any, true);
  if (!enabled) throw new Error('WinZapp call media bridge could not be enabled');
  return true;
}

async function stopAudioBridge(req: Request): Promise<void> {
  await setCallMediaBridgeActive(req.client as any, false);
}

export async function acceptCall(req: Request, res: Response) {
  try {
    await prepareAudioBridge(req);
    ok(res, await evaluateWppCall(req, 'accept', req.body || {}));
  } catch (error) {
    await stopAudioBridge(req);
    fail(req, res, 'acceptCall', error);
  }
}

export async function enableCallAudio(req: Request, res: Response) {
  try {
    ok(res, { enabled: await prepareAudioBridge(req) });
  } catch (error) {
    fail(req, res, 'enableCallAudio', error);
  }
}

export async function rejectCall(req: Request, res: Response) {
  try {
    // One that waits during another call: that call and its sound go on.
    // Nor for one that stopped waiting a moment before.
    const waited = await getWhatsappPage(req).evaluate((callId: string) => {
      const waiting = (window as any).__winzappCallWaiting;
      if (waiting?.decline(callId) === true) return 'declined';
      return waiting?.notRinging?.(callId) === true ? 'over' : '';
    }, String(req.body?.callId || ''));
    if (waited) {
      ok(res, { handled: waited === 'declined', via: 'call-waiting' });
      return;
    }
    await installAudioBridge(req);
    await stopAudioBridge(req);
    ok(res, await evaluateWppCall(req, 'reject', req.body || {}));
  } catch (error) {
    fail(req, res, 'rejectCall', error);
  }
}

export async function endCall(req: Request, res: Response) {
  try {
    await installAudioBridge(req);
    await stopAudioBridge(req);
    ok(res, await evaluateWppCall(req, 'end', req.body || {}));
  } catch (error) {
    fail(req, res, 'endCall', error);
  }
}

export async function ensureCallEnded(req: Request, res: Response) {
  try {
    await installAudioBridge(req);
    const result = await evaluateWppCall(req, 'ensure-ended', req.body || {});
    // Only when it was THAT call: this runs seconds after the end, and by
    // then the user may be in a new call whose bridge must stay enabled.
    // WinZapp already stood the bridge down when it declared the end.
    if (result?.stillLive) await stopAudioBridge(req);
    ok(res, result);
  } catch (error) {
    fail(req, res, 'ensureCallEnded', error);
  }
}

export async function callStatus(req: Request, res: Response) {
  try {
    ok(res, await evaluateWppCall(req, 'status', req.body || {}));
  } catch (error) {
    fail(req, res, 'callStatus', error);
  }
}

export async function muteCall(req: Request, res: Response) {
  try {
    ok(res, await evaluateWppCall(req, 'mute', req.body || {}));
  } catch (error) {
    fail(req, res, 'muteCall', error);
  }
}

export async function upgradeCallToVideo(req: Request, res: Response) {
  try {
    ok(res, await evaluateWppCall(req, 'upgrade-video', req.body || {}));
  } catch (error) {
    fail(req, res, 'upgradeCallToVideo', error);
  }
}

export async function offerCall(req: Request, res: Response) {
  try {
    const body = req.body || {};
    if (!body.to) {
      res.status(400).json({ status: 'error', message: 'Parameter to is required!' });
      return;
    }
    await prepareAudioBridge(req);
    const stopWatching = watchOutgoingCallNotices(req);
    try {
      ok(res, await evaluateWppCall(req, 'offer', body));
    } finally {
      stopWatching();
    }
  } catch (error) {
    await stopAudioBridge(req);
    fail(req, res, 'offerCall', error);
  }
}

export async function offerGroupCall(req: Request, res: Response) {
  try {
    const body = req.body || {};
    if (!body.groupJid) {
      res.status(400).json({ status: 'error', message: 'Parameter groupJid is required!' });
      return;
    }
    await prepareAudioBridge(req);
    const stopWatching = watchOutgoingCallNotices(req);
    try {
      ok(res, await evaluateWppCall(req, 'group-offer', body));
    } finally {
      stopWatching();
    }
  } catch (error) {
    await stopAudioBridge(req);
    fail(req, res, 'offerGroupCall', error);
  }
}

export async function ongoingGroupCall(req: Request, res: Response) {
  try {
    ok(res, await evaluateWppCall(req, 'group-ongoing', req.body || {}));
  } catch (error) {
    fail(req, res, 'ongoingGroupCall', error);
  }
}

export async function ongoingCalls(req: Request, res: Response) {
  try {
    ok(res, await evaluateWppCall(req, 'ongoing-list'));
  } catch (error) {
    fail(req, res, 'ongoingCalls', error);
  }
}

export async function callParticipants(req: Request, res: Response) {
  try {
    ok(res, await evaluateWppCall(req, 'participants', req.body || {}));
  } catch (error) {
    fail(req, res, 'callParticipants', error);
  }
}

export async function addCallParticipants(req: Request, res: Response) {
  try {
    const body = req.body || {};
    if (!body.callId || !Array.isArray(body.participants) || body.participants.length === 0) {
      res.status(400).json({ status: 'error', message: 'Parameters callId and participants are required!' });
      return;
    }
    ok(res, await evaluateWppCall(req, 'group-invite',
      { callId: String(body.callId), participants: body.participants.map(String) }));
  } catch (error) {
    fail(req, res, 'addCallParticipants', error);
  }
}

export async function joinGroupCall(req: Request, res: Response) {
  try {
    const body = req.body || {};
    if (!body.callId || !(body.chatJid || body.groupJid)) {
      res.status(400).json({ status: 'error', message: 'Parameters callId and chatJid are required!' });
      return;
    }
    await evaluateWppCall(req, 'group-join-check', body);
    await prepareAudioBridge(req);
    ok(res, await evaluateWppCall(req, 'group-join', body));
  } catch (error) {
    // An incoming/new call can replace this attempt while its POST is pending.
    // Its media bridge belongs to that call, even when our join failed.
    let mayStop = false;
    try {
      mayStop = await getWhatsappPage(req).evaluate((callId: string) =>
        (window as any).__winzappGroupCallRuntime?.mayStopAudio(callId) === true,
      req.body?.callId);
    } catch (_) { /* A lost page cannot prove it is safe to stop another call. */ }
    if (mayStop) await stopAudioBridge(req);
    fail(req, res, 'joinGroupCall', error);
  }
}

/**
 * Call links (callLinkRuntime.ts): create one, join its call, and for the
 * call's admin the people in its waiting room. Only the join needs VoIP warm
 * and the media bridge; the rest never acquires a device.
 */
async function evaluateCallLink(req: Request, action: string, payload: any = {}) {
  const page = getWhatsappPage(req);
  if (action === 'join') {
    await warmCallVoipRuntime(req.client, (req as any).logger);
    await page.evaluate(installVoipInitPolicyInPage);
  }
  await page.evaluate(installCallLinkRuntimeInPage);
  return page.evaluate(({ action, payload }) => {
    const runtime = (window as any).__winzappCallLinkRuntime;
    if (action === 'create') return runtime.create(payload.isVideo === true);
    if (action === 'check') return runtime.check(payload);
    if (action === 'join') return runtime.join(payload);
    if (action === 'waiting-room') return runtime.waitingRoom(payload.callId);
    if (action === 'admit') return runtime.admit(payload);
    if (action === 'may-stop') return runtime.mayStopAudio();
    throw new Error(`Unsupported call link action: ${action}`);
  }, { action, payload });
}

export async function createCallLink(req: Request, res: Response) {
  try {
    ok(res, await evaluateCallLink(req, 'create', { isVideo: req.body?.isVideo === true }));
  } catch (error) {
    fail(req, res, 'createCallLink', error);
  }
}

export async function joinCallLink(req: Request, res: Response) {
  const body = req.body || {};
  if (typeof body.link !== 'string' || !body.link) {
    res.status(400).json({ status: 'error', message: 'Parameter link is required!' });
    return;
  }
  try {
    await evaluateCallLink(req, 'check', { link: body.link });
    await prepareAudioBridge(req);
    ok(res, await evaluateCallLink(req, 'join', { link: body.link }));
  } catch (error) {
    // As joinGroupCall: the bridge may belong to a call that replaced this one.
    let mayStop = false;
    try { mayStop = (await evaluateCallLink(req, 'may-stop')) === true; } catch (_) { /* unknown page */ }
    if (mayStop) await stopAudioBridge(req);
    fail(req, res, 'joinCallLink', error);
  }
}

export async function callLinkWaitingRoom(req: Request, res: Response) {
  if (!req.body?.callId) {
    res.status(400).json({ status: 'error', message: 'Parameter callId is required!' });
    return;
  }
  try {
    ok(res, await evaluateCallLink(req, 'waiting-room', { callId: String(req.body?.callId || '') }));
  } catch (error) {
    fail(req, res, 'callLinkWaitingRoom', error);
  }
}

export async function admitCallLinkPerson(req: Request, res: Response) {
  const body = req.body || {};
  if (!body.callId || typeof body.jid !== 'string' || !body.jid) {
    res.status(400).json({ status: 'error', message: 'Parameters callId and jid are required!' });
    return;
  }
  try {
    ok(res, await evaluateCallLink(req, 'admit',
      { callId: String(body.callId), jid: body.jid, admit: body.admit !== false }));
  } catch (error) {
    fail(req, res, 'admitCallLinkPerson', error);
  }
}

/**
 * While an outgoing call is being placed, WhatsApp Web can open a notice the
 * hidden page has no one to answer -- seen live calling a WhatsApp Business
 * account: "About this call. This business uses a secure service from Meta to
 * manage this call..." [Learn more] [Continue]. The offer then waits on it
 * until the request is aborted at 75 s and the call never rings.
 *
 * The user asked for this call, so this notice is answered with its primary
 * (last) button, WhatsApp's affirmative position, which keeps this independent
 * of the UI language. Only dialogs that appear during the offer are touched,
 * and only informational ones: a dialog must carry a link ("Learn more") to be
 * answered. A decision dialog -- "Unblock X to call?" with Cancel/Unblock, a
 * permission prompt -- has no link and is left alone, since its last button
 * can be a destructive one. What was answered is logged without the dialog
 * text (it can hold a contact or business name; see docs/traps/log-pii.md).
 *
 * One notice has no link and is answered by name: calling *from* a WhatsApp
 * Business account opens "About this call. Your business uses a secure service
 * from Meta to manage this call." where "Learn more" is a plain button beside
 * "Continue" (seen 2026-11-19, issue #831). WhatsApp marks it with
 * data-testid="coex-calling-first-time-modal", which does not depend on the UI
 * language; without it every call from such an account hung at 75 s.
 */
function watchOutgoingCallNotices(req: Request): () => void {
  const page = getWhatsappPage(req);
  const logger = (req as any).logger;
  let stopped = false;
  const tick = async () => {
    if (stopped) return;
    try {
      const answered: number[] = await page.evaluate(() => {
        const win = window as any;
        const seen: WeakSet<Element> = (win.__winzappCallNoticesSeen ||= new WeakSet());
        const out: number[] = [];
        for (const dialog of Array.from(document.querySelectorAll('[role="dialog"]'))) {
          if (seen.has(dialog)) continue;
          const buttons = Array.from(dialog.querySelectorAll('button,[role="button"]')) as HTMLElement[];
          if (!buttons.length || buttons.length > 3) continue;
          // An informational notice carries a "Learn more" link; a decision
          // dialog does not, and is not ours to answer. The Business
          // account's own first-call notice has a button instead of a link,
          // so it is recognised by the test id WhatsApp gives it.
          const knownNotice = !!dialog.querySelector('[data-testid="coex-calling-first-time-modal"]');
          if (!knownNotice && !dialog.querySelector('a[href],[role="link"]')) continue;
          seen.add(dialog);
          buttons[buttons.length - 1].click();
          out.push(buttons.length);
        }
        return out;
      });
      for (const count of answered) {
        logger?.info?.(`[call-notice] answered a notice with ${count} buttons while placing a call`);
      }
    } catch (_) {
      // page busy or navigating; try again on the next tick
    }
    if (!stopped) setTimeout(tick, 500);
  };
  // Dialogs already open before this call are not ours to answer.
  page
    .evaluate(() => {
      const win = window as any;
      const seen: WeakSet<Element> = (win.__winzappCallNoticesSeen ||= new WeakSet());
      document.querySelectorAll('[role="dialog"]').forEach((d) => seen.add(d));
    })
    .catch(() => undefined)
    .finally(() => setTimeout(tick, 250));
  const limit = setTimeout(() => (stopped = true), 60_000);
  return () => {
    stopped = true;
    clearTimeout(limit);
  };
}

export async function callDiagnostics(req: Request, res: Response) {
  try {
    const page = getWhatsappPage(req);
    await page.evaluate(installVoipInitPolicyInPage);
    const response = await page.evaluate(async () => {
      const win = window as any;
      const functions = win.WPP?.whatsapp?.functions || {};
      const conn = win.WPP?.whatsapp?.ConnStore || win.Store?.Conn || win.WPP?.whatsapp?.Conn;
      let backend: any = null;
      let backendError = '';
      try {
        backend = await functions.requireVoipJsBackend?.();
      } catch (error: any) {
        backendError = String(error?.stack || error?.message || error);
      }
      const stack = await functions.getVoipStackInterface?.().catch?.((error: any) => {
        backendError ||= String(error?.stack || error?.message || error);
        return null;
      });
      const permission = async (name: string) => {
        try {
          return (await navigator.permissions.query({ name } as any)).state;
        } catch (error: any) {
          return `error:${error?.message || error}`;
        }
      };
      const voipInit = win.__winzappReadVoipInitState(backend?.WAWebVoipInit || backend);
      return {
        userAgent: navigator.userAgent,
        webdriver: navigator.webdriver,
        secureContext: window.isSecureContext,
        mediaDevices: !!navigator.mediaDevices,
        getUserMedia: typeof navigator.mediaDevices?.getUserMedia,
        audioPermission: await permission('microphone'),
        videoPermission: await permission('camera'),
        rtcPeerConnection: typeof win.RTCPeerConnection,
        audioContext: typeof (win.AudioContext || win.webkitAudioContext),
        worker: typeof win.Worker,
        sharedWorker: typeof win.SharedWorker,
        webAssembly: typeof win.WebAssembly,
        crossOriginIsolated: win.crossOriginIsolated,
        requireBackend: typeof functions.requireVoipJsBackend,
        backendKeys: backend ? Object.keys(backend).sort() : [],
        backendError,
        initFunction: typeof (backend?.WAWebVoipInit?.initWAWebVoip || backend?.initWAWebVoip),
        stack: !!stack,
        stackMethods: stack ? Object.keys(stack).sort() : [],
        stackVoipInitArity: stack?.voipInit?.length,
        stackVoipInitSource: stack?.voipInit ? String(stack.voipInit).slice(0, 1200) : '',
        backendInitArity: (backend?.WAWebVoipInit?.initWAWebVoip || backend?.initWAWebVoip)?.length,
        backendInitSource: (backend?.WAWebVoipInit?.initWAWebVoip || backend?.initWAWebVoip)
          ? String(backend?.WAWebVoipInit?.initWAWebVoip || backend?.initWAWebVoip).slice(0, 1200)
          : '',
        emitterReady: voipInit.ready,
        emitterFailed: voipInit.failed,
        voipInit,
        callMediaBridge: (() => {
          const bridge = win.__winzappCallMediaBridge;
          return bridge ? {
            version: bridge.version || 0,
            // Which remote tap actually ran. The worklet is the fix for the
            // ~1% of buffers the ScriptProcessor dropped, and its Blob-URL
            // module can be refused by the page's CSP, so a build that fell
            // back has to be recognisable from the outside rather than
            // looking fixed.
            remoteTapMode: bridge.remoteTapMode || '',
            // The mic tap has its own mode: only the PEER can hear this side
            // chop, so a silent fallback here is otherwise found by someone
            // else's ears rather than by a diagnostic.
            micTapMode: bridge.micTapMode || '',
            audioWorkletStatus: bridge.audioWorkletStatus || 'unknown',
            enabled: !!bridge.enabled,
            micFramesPushed: bridge.micFramesPushed || 0,
            micBytesPushed: bridge.micBytesPushed || 0,
            micSamplesConsumed: bridge.micSamplesConsumed || 0,
            micTrackLive: bridge.micDestination?.stream?.getAudioTracks?.()[0]?.readyState === 'live',
          } : null;
        })(),
        retryFunction: typeof backend?.WAWebVoipInit?.retryWAWebVoipInitAfterFailure,
        isVoipInitialized: conn?.isVoipInitialized,
        connectionKeys: conn ? Object.keys(conn).filter((key) => /voip|call/i.test(key)).sort() : [],
      };
    });
    ok(res, response);
  } catch (error) {
    fail(req, res, 'callDiagnostics', error);
  }
}
