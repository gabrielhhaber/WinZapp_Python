/*
 * Copyright 2021 WPPConnect Team
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { create, SocketState, StatusFind } from '@wppconnect-team/wppconnect';
import { exec, execFile, execSync } from 'child_process';
import { Request } from 'express';
import * as fs from 'fs';
import * as path from 'path';

import { download } from '../controller/sessionController';
import { WhatsAppServer } from '../types/WhatsAppServer';
import { installContactPresenceBridge, forwardLegacyContactPresence, legacyPresenceOwnerCurrent } from './contactPresenceBridge';
import { installGroupPresenceBridge } from './groupPresenceBridge';
import chatWootClient from './chatWootClient';
import {
  ensureCallMediaBridge,
  prepareLinuxCallAudioEnvironment,
  warmCallVoipRuntime,
} from './callMediaBridge';
import { installAnnouncementReplyBridge } from './announcementReplyBridge';
import { installChannelsWatchBridge } from './channelsWatchBridge';
import { installChatClearedBridge } from './chatClearedBridge';
import { installMessageStarBridge } from './messageStarBridge';
import { installMessageDeleteBridge } from './messageDeleteBridge';
import { installChatSettingsBridge } from './chatSettingsBridge';
import { installChatTimerBridge } from './chatTimerBridge';
import { installMediaReuploadBridge } from './mediaReuploadBridge';
import { installMessagePinBridge } from './messagePinBridge';
import { installChatDeletedBridge } from './chatDeletedBridge';
import { installGroupMetadataBridge } from './groupMetadataBridge';
import { installContactStateBridge } from './contactStateBridge';
import { installProfilePictureBridge } from './profilePictureBridge';
import { installBlockStateBridge } from './blockStateBridge';
import { installPrivacyEventsBridge } from './privacyEventsBridge';
import { installEventsWatchBridge } from './eventsWatchBridge';
import { installCallPageHooks } from './callPageHooks';
import { installCallParticipantsBridge } from './callParticipantsBridge';
import {
  autoDownload,
  callWebHook,
  probeIsConnected,
  startHelper,
} from './functions';
import { tryBeginSessionStart } from './sessionMaintenance';
import { clientsArray, eventEmitter } from './sessionUtil';
import Factory from './tokenStore/factory';

// Statuses a session can hold while it is still on its way to CONNECTED. A
// pairing moves it off INITIALIZING: exportQR() and exportPhoneCode() set
// QRCODE/PHONECODE, statusFind sets notLogged. On a fast link the CONNECTED
// state event fires before checkStateSession() subscribes, which leaves the
// isConnected() probe in start() as the only thing that can promote the
// session. Accepting INITIALIZING alone left it reporting PHONECODE on a linked
// device: the phone showed it connected, session-logged never went out, and
// the pairing dialog stayed open. Terminal states set by the state listener
// (UNPAIRED, TIMEOUT...) stay out of this set.
const PRE_CONNECTED_STATUSES = new Set([
  'INITIALIZING',
  'QRCODE',
  'PHONECODE',
  'notLogged',
]);

/**
 * Kill the actual Puppeteer/Chrome browser process (and its tree of child
 * renderer/GPU processes) behind `page`, given a live handle to it.
 *
 * This is the precise, preferred kill path — used whenever a `page` is
 * actually available (e.g. closeSession() on an already-created session).
 * `page.browser().process()` returns Node's own ChildProcess for a
 * locally-launched browser; Node's `ChildProcess.kill()` alone only signals
 * that one process on Windows (Windows has no process-group SIGKILL
 * cascade), so this shells out to `taskkill /T` for the actual tree-kill —
 * the same thing @puppeteer/browsers' own Process.kill() does internally.
 * Falls back to forceKillByUserDataDir() (below) when no page/pid is
 * available, e.g. mid-pairing, before create() has returned.
 */
/**
 * Page-side half of the call-state poll watchdog (runs via page.evaluate, so
 * it must stay self-contained). Re-arms the poll when its last tick is older
 * than `staleMs`; the poll ticks every 250 ms, so a stale heartbeat means its
 * timer is gone, not slow.
 */
export const CALL_STATE_POLL_WATCHDOG_MS = 3000;
export const CALL_STATE_POLL_STALE_MS = 2000;
export function reviveStalledCallStatePoll(staleMs: number): string {
  const w = window as any;
  if (typeof w.__winzappRearmCallStatePoll !== 'function') return 'absent';
  const last = Math.min(
    Number(w.__winzappCallStatePollLastTick || 0),
    Number(w.__winzappIncomingCallPollLastTick || 0)
  );
  if (Date.now() - last < staleMs) return 'ok';
  w.__winzappRearmCallStatePoll();
  return 'rearmed';
}

function forceKillBrowserProcess(page: any, logger?: any): boolean {
  let pid: number | undefined;
  try {
    pid = page?.browser?.()?.process?.()?.pid;
    if (!pid) return false;
    if (process.platform === 'win32') {
      execSync(`taskkill /pid ${pid} /T /F`, { stdio: 'ignore' });
    } else {
      process.kill(pid, 'SIGKILL');
    }
    logger?.info?.(
      `[forceKillBrowserProcess] Killed browser process ${pid} and its tree`
    );
    return true;
  } catch (e: any) {
    logger?.warn?.(
      `[forceKillBrowserProcess] Failed to kill browser process ${pid}: ${
        e?.message || e
      }`
    );
    return false;
  }
}

/** Closes the browser of a start that failed after it opened. Bounded: a page
 * that no longer answers must not keep the session from starting again. One
 * that does not close is killed, and a leftover is found by the next start
 * (launchWithStaleBrowserRecovery()). */
async function closeFailedBrowser(client: any, logger?: any): Promise<void> {
  let timer: any;
  try {
    await Promise.race([
      client.close(),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('close timed out')), 10000);
      }),
    ]);
  } catch (e) {
    forceKillBrowserProcess(client.page, logger);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Best-effort fallback: kill whatever process (Chrome + its children) has
 * this session's userDataDir on its command line, used when there is no
 * live `page`/`pid` handle to kill precisely (e.g. shouldClose fires inside
 * catchQR/catchLinkCode, which run synchronously *during* `create()` —
 * before the `wppClient` it returns is even assigned, so nothing in this
 * file can reach the browser directly yet).
 *
 * This used to be `exec('pkill -9 -f "<userDataDir>"')` unconditionally.
 * `pkill` does not exist on Windows at all — Node's child_process.exec
 * spawns it via cmd.exe, which can't find the command, and the callback
 * here discarded the error — so on Windows this silently killed nothing,
 * ever. That's the root cause behind WinZapp's WhatsApp Web session
 * occasionally coming back "logged out" after exiting: closeSession()'s
 * fast path (see sessionController.ts) skips the graceful
 * `await client.close()` whenever the session isn't fully CONNECTED and
 * relies entirely on this function instead — silently doing nothing left
 * Chrome running, so WinZapp's own exit routine eventually had to
 * `taskkill /F /T` the whole Node process tree once its grace period ran
 * out, tearing down Chrome's profile (a LevelDB store) mid-write.
 */
/** How long a graceful browser close gets before the kill takes over. */
const GRACEFUL_CLOSE_MS = 8000;

/**
 * Ask this session's browser to close itself, and wait for it to actually go.
 *
 * Every force-kill in this file is a SIGKILL-equivalent (`taskkill /F`,
 * `Stop-Process -Force`, `pkill -9`) delivered to a Chrome that may be
 * mid-write. What it writes is WhatsApp Web's IndexedDB — the sole carrier of
 * the login, since WPPConnect's token store is empty on a real install — and
 * the failure that follows is not a corrupt database. Measured across several
 * losses on a real install: the profile comes back structurally perfect,
 * differing from a working snapshot only by ordinary LevelDB compaction, its
 * shutdown fingerprint identical to the one the next launch reads, and
 * WhatsApp Web still answers `post_logout=1` seven seconds in while an older
 * copy of the same profile authenticates. Nothing on disk is broken; the state
 * in it has stopped matching what the server expects, which is what killing a
 * browser part-way through a key rotation would produce.
 *
 * So: ask first, kill second. `client.close()` is wppconnect's own teardown
 * (browser.close(), which lets the page run its unload path and flush), and
 * this waits for the process to be gone rather than trusting the call.
 *
 * Returns true only when the browser is confirmed gone. Never throws — a
 * failure here just means the caller force-kills, which is what it did
 * unconditionally before.
 */
async function closeBrowserGracefully(
  session: string,
  logger?: any,
  timeoutMs: number = GRACEFUL_CLOSE_MS,
  candidate?: any
): Promise<boolean> {
  const client: any = candidate ?? clientsArray[session];
  const page: any = client?.page;
  let proc: any;
  try {
    proc = page?.browser?.()?.process?.();
  } catch (e) {}
  if (!client && !proc) return false;
  try {
    if (typeof client?.close === 'function') {
      await Promise.race([
        client.close(),
        new Promise((r) => setTimeout(r, timeoutMs)),
      ]);
    } else if (page?.browser) {
      await Promise.race([
        page.browser().close(),
        new Promise((r) => setTimeout(r, timeoutMs)),
      ]);
    }
  } catch (e: any) {
    logger?.warn?.(
      `[${session}] graceful browser close raised: ${e?.message || e}`
    );
  }
  // With no process handle there is nothing to observe, and the loop below
  // would read `alive` as false on its very first pass and report success in
  // the same millisecond it was called — for a browser it never touched. That
  // is not a confirmation, it is the absence of one, and the callers treat the
  // two as opposites: `true` means "the profile is free, go ahead", so a
  // caller that is about to relaunch skips the kill and walks straight back
  // into the lock. Measured on 2026-09-10, where it kept an account offline
  // through every 30s retry for hours. Say so instead; an unconfirmed close
  // costs the caller a force-kill, which is what it did unconditionally
  // before this function existed.
  if (!proc) {
    logger?.warn?.(
      `[${session}] no browser process handle to confirm the close against — ` +
        'treating it as unconfirmed.'
    );
    return false;
  }
  // The call returning is not the process being gone. Poll for the exit so a
  // caller that is about to relaunch against this very profile does not race
  // a Chrome that is still flushing it.
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const alive = proc.exitCode === null && proc.signalCode === null;
    if (!alive) {
      logger?.info?.(`[${session}] browser closed gracefully.`);
      return true;
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  logger?.warn?.(
    `[${session}] browser did not close within ${timeoutMs}ms — falling back to the kill.`
  );
  return false;
}

function forceKillByUserDataDir(
  userDataDir: string,
  logger?: any
): Promise<void> {
  if (!userDataDir) return Promise.resolve();
  // Returns a promise so a caller that must not race the kill can await it.
  // Every pre-existing call site ignores the return value and keeps the old
  // fire-and-forget behaviour unchanged; only the stale-browser recovery
  // below needs to know when the process is actually gone, because it relaunches
  // Chrome against the very profile this is unlocking.
  return new Promise<void>((resolve) => {
  if (process.platform === 'win32') {
    // Windows has no built-in "kill by command-line substring" either, so
    // this uses PowerShell's CIM/WMI process query — the closest equivalent
    // to `pkill -f` available without a third-party dependency.
    //
    // Critical gotcha: the filter text ends up embedded verbatim in this
    // very powershell.exe's own `-Command` argument, so its own CommandLine
    // always matches the `-like` pattern too. Without excluding $PID, the
    // query finds and Stop-Process's *itself* mid-script on every single
    // invocation — it never reaches the process it was meant to kill, exits
    // with a bare non-zero code and no stdout/stderr, and the real stale
    // Chrome process (holding the userDataDir profile lock) survives. That
    // silent 100%-failure is exactly what let a locked profile force a full
    // API/Node restart to clear on the next pairing attempt.
    //
    // Second half of the same gotcha: the pattern has to be separator- and
    // shortname-agnostic. Both call sites below pass `userDataDir/<session>`
    // with a FORWARD slash, but that value never reaches Chrome verbatim —
    // createSessionUtil hands puppeteer the relative `./userDataDir/<session>`
    // and ChromeLauncher resolves it (`path.resolve()`) before building the
    // argument, so the process's real CommandLine reads
    // `--user-data-dir=C:\<install path>\api\userDataDir\<session>`:
    // backslashes, and possibly 8.3-shortened components anywhere in the
    // install path (`PROGRA~1`-style) when it has spaces or long names.
    // PowerShell's `-like` treats `\` and `/` as ordinary, non-interchangeable
    // characters, so the forward-slash filter matched the real Chrome process
    // exactly zero times — the only process it ever matched was the
    // powershell.exe running the query itself, whose `-Command` argument does
    // contain the forward-slash text verbatim. That is why the $PID exclusion
    // above, on its own, only turns the self-kill into a silent no-op.
    // Collapsing every run of separators into a `*` wildcard matches just the
    // tail of the path, which is immune to both the separator flavour and to
    // 8.3 shortening of the parent directories. The `-like` metacharacters are
    // backtick-escaped first (a backtick survives a single-quoted PowerShell
    // string literal and is exactly what `-like` reads as "literal next
    // character"), so a session id is never mistaken for a wildcard.
    const psFilter = userDataDir
      .replace(/'/g, "''")
      .replace(/[`*?[\]]/g, '`$&')
      .replace(/[\\/]+/g, '*');
    const script =
      `$mypid = $PID; ` +
      `Get-CimInstance Win32_Process | ` +
      `Where-Object { $_.ProcessId -ne $mypid -and $_.CommandLine -like '*${psFilter}*' } | ` +
      `ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }`;
    execFile(
      'powershell.exe',
      ['-NoProfile', '-NonInteractive', '-Command', script],
      (err) => {
        if (err) {
          logger?.warn?.(
            `[forceKillByUserDataDir] PowerShell kill failed: ${err.message}`
          );
        }
        resolve();
      }
    );
  } else {
    exec(`pkill -9 -f "${userDataDir}"`, () => resolve());
  }
  });
}

/**
 * Chrome files that let a profile reopen the tabs it had last time.
 *
 * `Sessions/Session_*` and `Sessions/Tabs_*` are the live records; the four
 * loose files are the legacy pair plus the copy Chrome promotes on startup.
 * All of them are caches of window state, never credentials — the WhatsApp
 * login lives in the profile's IndexedDB and nothing here touches it.
 */
const RESTORABLE_SESSION_FILES = [
  'Last Session',
  'Last Tabs',
  'Current Session',
  'Current Tabs',
];

/**
 * Stop this session's Chrome profile from restoring the tabs it had open, and
 * do it before every launch.
 *
 * WPPConnect drives exactly one page. A profile that restores tabs hands it
 * more, and the extra ones are actively harmful rather than merely untidy:
 * they are opened by Chrome itself, so they never pass through start.js's
 * document-only interception (they load whatever build Meta is serving right
 * now, not the pinned one) and never receive wppconnect's user-agent
 * override, so WhatsApp answers them with "WhatsApp works with Google Chrome
 * 100 or newer". They still share the profile's IndexedDB and the single
 * WAWebBackendWorker with the page that matters, and they are enough to push
 * it past the 30s `injectApi()` waits for `WAPI && Store && WPP.isReady`.
 *
 * Measured live on 2026-09-10, by attaching to the wedged browser: three
 * web.whatsapp.com tabs, two of them on the unsupported-browser screen with
 * `HeadlessChrome/148.0.0.0` and no wa-js at all, and one — the puppeteer
 * page, user-agent `Chrome/102.0.5005.63` — fully logged in with
 * `WPP.isReady === true`, having got there only *after* injectApi had already
 * timed out. The session was never logged out; it was starved.
 *
 * The loop is self-feeding, which is why it never recovered on its own: the
 * timeout leaves Chrome alive, the recovery force-kills it, a force-killed
 * Chrome has no clean exit recorded, and the next launch therefore restores
 * the tabs of the run before — one more each time.
 *
 * Two halves, because either one alone leaves a way back in. The files are
 * removed, and `exit_type` is set to `Normal` in Preferences, since a profile
 * whose last exit was not recorded as clean is one Chrome offers to restore
 * regardless of what is left in Sessions/.
 *
 * Best-effort by construction: every failure is swallowed. This runs on the
 * startup path of every session, and a profile that cannot be tidied is not a
 * reason to refuse to start one.
 */
function clearRestorableSession(profileDir: string, logger?: any): void {
  if (!profileDir) return;
  try {
    const defaultDir = path.join(profileDir, 'Default');
    const sessionsDir = path.join(defaultDir, 'Sessions');
    let removed = 0;
    try {
      for (const name of fs.readdirSync(sessionsDir)) {
        if (!/^(Session|Tabs)_/.test(name)) continue;
        try {
          fs.unlinkSync(path.join(sessionsDir, name));
          removed++;
        } catch (e) {}
      }
    } catch (e) {}
    for (const name of RESTORABLE_SESSION_FILES) {
      try {
        fs.unlinkSync(path.join(defaultDir, name));
        removed++;
      } catch (e) {}
    }

    // Merge, never rewrite. Preferences carries far more than the exit
    // record, and replacing the file would drop settings this profile has
    // accumulated. An unreadable or unparseable file is left exactly as it
    // is — the file deletions above already do most of the work.
    const prefsPath = path.join(defaultDir, 'Preferences');
    try {
      const prefs = JSON.parse(fs.readFileSync(prefsPath, 'utf8'));
      if (prefs && typeof prefs === 'object') {
        prefs.profile = prefs.profile || {};
        if (
          prefs.profile.exit_type !== 'Normal' ||
          prefs.profile.exited_cleanly !== true
        ) {
          prefs.profile.exit_type = 'Normal';
          prefs.profile.exited_cleanly = true;
          // Temp + rename, never in place. writeFileSync truncates first, and
          // this can run while a stale Chrome still owns the profile (rung one
          // runs before any kill) — a death between the truncate and the write
          // would hand Chrome an unparseable Preferences and a reset profile.
          // Chrome writes this file the same way, for the same reason.
          const prefsTmp = prefsPath + '.winzapp.tmp';
          fs.writeFileSync(prefsTmp, JSON.stringify(prefs), 'utf8');
          fs.renameSync(prefsTmp, prefsPath);
        }
      }
    } catch (e) {}

    if (removed) {
      logger?.info?.(
        `[clearRestorableSession] dropped ${removed} restorable-tab file(s) ` +
          `from ${profileDir}`
      );
    }
  } catch (e: any) {
    logger?.warn?.(
      `[clearRestorableSession] could not tidy ${profileDir}: ${e?.message || e}`
    );
  }
}

/**
 * Does this launch failure mean "a Chrome we lost track of still holds the
 * profile"?
 *
 * puppeteer's ChromeLauncher throws it verbatim:
 *
 *   The browser is already running for <dir>. Use a different `userDataDir`
 *   or stop the running browser first.
 *
 * Matched on the wording rather than on an error class because puppeteer
 * throws a plain Error here. Deliberately narrow: it must NOT match
 * "Session not found"-style messages, for the same reason `chat not found`
 * is matched by its exact phrase and not by its status code.
 */
function isStaleBrowserLockError(error: any): boolean {
  const message = String(error?.message ?? error ?? '');
  return /browser is already running for/i.test(message);
}

// How long to let Windows finish releasing the profile lock after the kill
// returns. Stop-Process is asynchronous with respect to the file handles the
// process held: relaunching Chrome the same millisecond hits the identical
// error and burns the one retry for nothing.
const STALE_BROWSER_RELEASE_MS = 1500;

/**
 * Start a session, and if the only thing standing in the way is a Chrome
 * nobody is holding a handle to any more, kill it and try once more.
 *
 * This is a recovery from a state WinZapp can reach on its own and could not
 * leave. Whenever a session dies *after* its browser launched — the injection
 * of wa-js timing out is the case that produced this, but a crashed
 * WPPConnect-side await does it too — the browser stays alive holding
 * `userDataDir/<session>`, while `client.status` goes to CLOSED. Python's
 * health checker sees CLOSED and POSTs /start-session, puppeteer refuses
 * because the profile is locked, the status stays CLOSED, and the next poll
 * does exactly the same thing 30s later. Forever: nothing in that loop ever
 * touches the process holding the lock. Measured on a real install
 * (2026-09-07), identically across two consecutive launches, and only broken
 * by the user giving up and disconnecting by hand.
 *
 * Killing here is safe precisely because of where it sits. createSessionUtil()
 * has already refused to run for any session whose status is not CLOSED, so a
 * browser still holding this profile is by definition one no live session
 * owns — and the profile is per session, so nothing another account is using
 * can match. That is also why the kill is scoped to this session's
 * userDataDir and never to "Chrome".
 *
 * Exactly one retry: if the relaunch hits the same error, something is holding
 * that profile that we cannot kill (another Windows user, a debugger, an
 * antivirus), and a loop would spin Chrome launches forever. Let it fail and
 * be logged instead.
 */
async function launchWithStaleBrowserRecovery(
  launch: () => Promise<any>,
  userDataDir: string,
  session: string,
  logger?: any,
  profileDir?: string
): Promise<any> {
  // Before every attempt, not just the first: an attempt that got far enough
  // to start Chrome can write a fresh Sessions/ record on its way down.
  const attempt = () => {
    if (profileDir) clearRestorableSession(profileDir, logger);
    return launch();
  };
  try {
    return await attempt();
  } catch (error: any) {
    if (!isStaleBrowserLockError(error)) throw error;
    logger?.warn?.(
      `[${session}] Chrome is still holding this session's profile although no ` +
        'session owns it — killing it and starting once more.'
    );
    // The orphan holding this profile very often still has its client object
    // in clientsArray — createSessionUtil() refuses to run unless the session
    // reports CLOSED, but a status of CLOSED does not mean the browser went
    // away. When it is reachable, close it properly rather than SIGKILLing a
    // Chrome that is holding this session's login database open.
    let forceKilled = false;
    if (!(await closeBrowserGracefully(session, logger))) {
      await forceKillByUserDataDir(userDataDir, logger);
      forceKilled = true;
    }
    await new Promise((resolve) =>
      setTimeout(resolve, STALE_BROWSER_RELEASE_MS)
    );
    try {
      const client = await attempt();
      logger?.info?.(
        `[${session}] Recovered from a stale browser profile lock.`
      );
      return client;
    } catch (retryError: any) {
      // The graceful close reporting success is not evidence that THIS
      // profile was released — it only ever speaks for the client object in
      // clientsArray, and the Chrome holding the lock is very often a
      // different, older process that no client object points at any more.
      // Measured on 2026-09-10: the close and its "browser closed gracefully"
      // line landed in the same millisecond as the warning above (nothing was
      // actually closed — there was no process handle to watch), the kill was
      // skipped because of it, the retry hit the identical lock, and the
      // account stayed offline through fifteen accumulated orphan Chromes.
      // The profile still being locked is the proof, so escalate on it.
      if (!forceKilled && isStaleBrowserLockError(retryError)) {
        logger?.warn?.(
          `[${session}] the graceful close did not free the profile — ` +
            'killing whatever still holds it.'
        );
        await forceKillByUserDataDir(userDataDir, logger);
        await new Promise((resolve) =>
          setTimeout(resolve, STALE_BROWSER_RELEASE_MS)
        );
        try {
          const client = await attempt();
          logger?.info?.(
            `[${session}] Recovered from a stale browser profile lock after ` +
              'the fallback kill.'
          );
          return client;
        } catch (finalError: any) {
          logger?.error?.(
            `[${session}] Still could not start after killing the profile ` +
              `holder: ${finalError?.message ?? finalError}`
          );
          throw finalError;
        }
      }
      logger?.error?.(
        `[${session}] Still could not start after clearing the profile lock: ` +
          `${retryError?.message ?? retryError}`
      );
      throw retryError;
    }
  }
}

/**
 * Restore `MsgKey.prototype._serialized` inside the WhatsApp Web page.
 *
 * WhatsApp Web's minified build renamed the `_serialized` getter on MsgKey to
 * `$1` (the Wid class, used for chat/contact ids, was NOT affected — only
 * MsgKey). WPPConnect's serializer is hardcoded against the old name:
 *
 *     WAPI._serializeMessageObj = e => Object.assign(
 *       WAPI._serializeRawObj(e), { id: e.id._serialized, ... })
 *
 * so `id` became `undefined` and JSON.stringify dropped the property outright.
 * Every message returned by get-messages arrived with no id at all, WinZapp
 * normalized it to `key.id = ""`, and DatabaseManager dropped 100% of them as
 * id-less (a chat list with unread counts over a database with zero messages).
 * `quotedMsgId` and `quotedParticipant` were silently lost the same way.
 *
 * The getter below reads `$1` when present and otherwise rebuilds the id from
 * the MsgKey's own fields, which is exactly the format WhatsApp itself uses
 * (`false_120363127023984493@g.us_AC9249DF…`). That second path is what keeps
 * this working if a future build renames `$1` again.
 */
async function restoreMsgKeySerialized(
  page: any,
  logger: any,
  session: string
) {
  if (!page) return;
  try {
    const result = await page.evaluate(() => {
      const install = () => {
        const MK = (window as any).WPP?.whatsapp?.MsgKey;
        // wa-js is injected asynchronously after each navigation, so on the
        // page-reload path MsgKey usually does not exist yet on the first try.
        if (!MK || !MK.prototype) return false;
        // `in` walks the prototype chain — an unaffected build already has it.
        if ('_serialized' in MK.prototype) return true;
        Object.defineProperty(MK.prototype, '_serialized', {
          configurable: true,
          get() {
            if (typeof this.$1 === 'string' && this.$1) return this.$1;
            const jid = (w: any) =>
              typeof w === 'string' ? w : w?._serialized ?? w?.$1 ?? '';
            const remote = jid(this.remote);
            if (!remote || !this.id) return '';
            const participant = jid(this.participant);
            return (
              `${!!this.fromMe}_${remote}_${this.id}` +
              (participant ? `_${participant}` : '')
            );
          },
        });
        return true;
      };
      if (install()) return 'installed';
      // Retry in the background rather than awaiting here: blocking the
      // evaluate would stall session startup for as long as wa-js takes.
      let tries = 0;
      const timer = setInterval(() => {
        if (install() || ++tries > 60) clearInterval(timer);
      }, 500);
      return 'scheduled (wa-js not ready yet)';
    });
    logger.info(`[${session}] MsgKey._serialized shim: ${result}`);
  } catch (e: any) {
    // Never fatal: without the shim messages lose their ids, but the session
    // itself is still perfectly usable.
    logger.error(
      `[${session}] Failed to install MsgKey._serialized shim: ${
        e?.message || e
      }`
    );
  }
}

/**
 * Adapt WhatsApp Web's status sender to WA-JS's positional call.
 *
 * WA-JS 4.6.0 wraps WAWebSendMsgJob.encryptAndSendMsg and, for a
 * status@broadcast record, calls encryptAndSendStatusMsg(msg, proto, reporter)
 * positionally, inside a try/catch that turns ANY error into `return null`.
 * Current WhatsApp takes one object, { sendMsgRecord, msgProtobuf,
 * metricsReporter }, so the positional call throws, WA-JS swallows it and the
 * API only ever sees messageSendResult=ERROR_UNKNOWN - for text, image, video
 * and audio statuses alike.
 *
 * The first version of this shim wrapped encryptAndSendMsg itself, which only
 * works while it is the OUTERMOST wrapper. Measured over CDP on 2026-09-23
 * (WhatsApp Web 2.3000.1048298845): WA-JS's wrapper had ended up outside ours,
 * a fake status record reached encryptAndSendStatusMsg with 3 positional
 * arguments, and every post failed again. So the adapter now sits on
 * encryptAndSendStatusMsg: WA-JS reads that export live (the same probe saw a
 * replacement take effect), so both call shapes are served whatever order the
 * wrappers were installed in. An object call - WhatsApp's own - passes
 * through untouched.
 *
 * WA-JS 4.6.1 learned the object form itself (its wrapper calls
 * encryptAndSendStatusMsg({ metricsReporter, msgProtobuf, sendMsgRecord })
 * when the export's .length is 1, positionally otherwise). It reads the export
 * live too, so the two do not double-wrap: this adapter has length 1, WA-JS
 * then makes the object call, and the adapter passes it through. On 4.6.0, or
 * when something wrapping the sender reports length 0, the positional call is
 * what arrives and the adapter converts it. Both libraries are served by the
 * same code.
 */
async function restoreStatusSender(page: any, logger: any, session: string) {
  if (!page) return;
  try {
    const result = await page.evaluate(() => {
      // Returns what it did as a string, or '' when WhatsApp is not ready yet:
      // the log line is the first thing read when statuses fail again, so it
      // must say "skipped" when it skipped, and which length it saw.
      const install = (): string => {
        const wpp = (window as any).WPP;
        if (!wpp?.loader?.moduleRequire) return '';

        try {
          const statusModule = wpp.loader.moduleRequire(
            'WAWebEncryptAndSendStatusMsg'
          );
          const sendStatus = statusModule?.encryptAndSendStatusMsg;
          if (typeof sendStatus !== 'function') return '';
          if (sendStatus.__winzappPositionalAdapter) return 'already installed';
          // Current WhatsApp takes one object (length 1); a wrapper around it
          // - WA-JS's own wrapFunction shape, (...r) => t(e, ...r) - reports 0.
          // Only a sender declaring 2+ parameters still takes the positional
          // call WA-JS makes, and needs no adapter.
          if (sendStatus.length > 1) {
            return `skipped: sender takes ${sendStatus.length} positional args`;
          }

          const adapted = function (this: any, first: any, ...rest: any[]) {
            if (first && typeof first === 'object' && 'sendMsgRecord' in first) {
              return sendStatus.call(this, first, ...rest);
            }
            const [msgProtobuf, metricsReporter] = rest;
            return sendStatus.call(this, {
              sendMsgRecord: first,
              msgProtobuf,
              metricsReporter,
            });
          };
          (adapted as any).__winzappPositionalAdapter = true;
          statusModule.encryptAndSendStatusMsg = adapted;
          return `installed (sender length ${sendStatus.length})`;
        } catch (e) {
          return '';
        }
      };

      const now = install();
      if (now) return now;
      let tries = 0;
      const timer = setInterval(() => {
        const outcome = install();
        if (outcome || ++tries > 60) {
          clearInterval(timer);
          // Reaches wppconnect.log through the page console forwarder.
          console.log(
            `[browser-evaluate] status sender shim: ${
              outcome || 'gave up (WhatsApp modules never became ready)'
            }`
          );
        }
      }, 500);
      return 'scheduled (WhatsApp modules not ready yet)';
    });
    logger.info(`[${session}] status sender shim: ${result}`);
  } catch (e: any) {
    logger.error(
      `[${session}] Failed to install status sender shim: ${e?.message || e}`
    );
  }
}

/**
 * Give WhatsApp Web a durable storage bucket.
 *
 * In a headless, freshly-created Chrome profile the persistent-storage
 * permission defaults to 'prompt', and since there is nobody to answer a
 * prompt Chrome resolves it to a denial: navigator.storage.persist() returns
 * false and WhatsApp Web logs
 *   [storage] storage bucket persistence denied (aquire-persistent-storage-denied)
 * A non-durable bucket still works — it is merely evictable under storage
 * pressure — so this is a robustness fix, not the history-sync fix. (What
 * actually stalled history sync was the blanket request interception hanging
 * the backend worker's cross-origin imports; see the long note in start.js.)
 *
 * Two details, both measured against this exact Chrome build rather than
 * assumed, because getting either wrong leaves the grant silently ineffective:
 *
 *   * The CDP session must stay attached. `Browser.grantPermissions` is a
 *     session-scoped override — detaching resets the origin straight back to
 *     'prompt'. The earlier version of this function called cdp.detach()
 *     immediately after granting, which is why the log kept reporting
 *     permission 'prompt' and persisted false even though the grant itself
 *     succeeded. The session is parked on the page so it outlives this call.
 *
 *   * No puppeteer overridePermissions() here. That call replaces the whole
 *     granted set for the origin, so asking for ['notifications'] flips
 *     durableStorage from 'prompt' to 'denied' — measurably worse than doing
 *     nothing. The CDP grant below covers notifications anyway. The same single
 *     grant also covers audioCapture so WhatsApp's VoIP bootstrap sees
 *     microphone permission as granted while WinZapp's page patch still
 *     replaces the physical microphone with the Python PCM bridge.
 *
 * Best-effort throughout: never throw from here.
 */
async function grantPersistentStorage(page: any, logger: any, session: string) {
  if (!page) return;
  const origin = 'https://web.whatsapp.com';
  try {
    // durableStorage has no puppeteer-level name, so it goes over raw CDP.
    // Reuse one session per page: a fresh one per navigation would be fine,
    // but each detach would revoke what the previous one granted.
    if (!page.__wzPermissionSession) {
      page.__wzPermissionSession = await page.createCDPSession();
    }
    await page.__wzPermissionSession.send('Browser.grantPermissions', {
      origin,
      // This fork supports video calls. Grant both capture permissions while
      // the page bridge substitutes Python-owned microphone/camera tracks.
      permissions: ['durableStorage', 'notifications', 'audioCapture', 'videoCapture'],
    });
  } catch (e: any) {
    page.__wzPermissionSession = null;
    logger?.warn?.(
      `[${session}] Browser.grantPermissions failed: ${e?.message || e}`
    );
  }
  try {
    const state = await page.evaluate(async () => {
      const out: any = {};
      out.notificationApi = typeof (globalThis as any).Notification;
      try {
        out.permission = (
          await navigator.permissions.query({
            name: 'persistent-storage' as PermissionName,
          })
        ).state;
      } catch (e: any) {
        out.permission = `query-failed: ${e?.message || e}`;
      }
      try {
        out.persisted = await navigator.storage.persisted();
        if (!out.persisted) out.granted = await navigator.storage.persist();
        out.persistedAfter = await navigator.storage.persisted();
      } catch (e: any) {
        out.persistError = String(e?.message || e);
      }
      return out;
    });
    // Logged at info even on success: this single line is the fastest way to
    // tell a session that can ingest history from one that silently cannot.
    logger?.info?.(`[${session}] persistent storage: ${JSON.stringify(state)}`);
    if (!state?.persistedAfter) {
      logger?.warn?.(
        `[${session}] WhatsApp Web did NOT get a persistent storage bucket — ` +
          `its database stays evictable, so Chrome may drop synced history ` +
          `under storage pressure.`
      );
    }
  } catch (e: any) {
    logger?.warn?.(
      `[${session}] Could not verify persistent storage: ${e?.message || e}`
    );
  }
}

export default class CreateSessionUtil {
  /**
   * `candidate` is for callers that clear `clientsArray[session]` immediately
   * after calling this: the graceful close needs the client, and reading it
   * back off the array would race that clear.
   *
   * `graceful` is false only where a close has *already* been tried and
   * failed — asking twice would just spend the caller's budget again.
   */
  async forceKillSession(
    session: string,
    logger?: any,
    candidate?: any,
    graceful = true,
    timeoutMs?: number
  ) {
    const client: any = candidate ?? clientsArray[session];
    // Ask before killing — see closeBrowserGracefully() for what a SIGKILL
    // mid-write costs here.
    if (graceful && (await closeBrowserGracefully(session, logger, timeoutMs, client)))
      return;
    // The precise kill can only ever reach this client's own page, so it is
    // unconditional. The directory scan cannot: it kills whoever holds the
    // profile, which after a takeover is a successor's browser — the
    // 03:55:50 incident killBrowserOrFallback() carries in its own comment.
    //
    // This guard is new because the path is new. closeBrowserGracefully()
    // used to answer `true` for a client with no page at all (during
    // create(), clientsArray[session] holds a stub and Object.assign() has
    // not run yet), so this returned early and killed nothing — which is how
    // the stale lock this branch fixes was reached in the first place. Now it
    // answers `false`, honestly, and the fallback below actually runs.
    if (!forceKillBrowserProcess(client?.page, logger)) {
      const current: any = clientsArray[session];
      if (current && client && current !== client) {
        logger?.warn?.(
          `[${session}] not killing the browser by userDataDir: this session ` +
            'has been taken over by a newer client, and the profile is its.'
        );
        return;
      }
      forceKillByUserDataDir(`userDataDir/${session}`, logger);
    }
  }

  startChatWootClient(client: any, allowedUrls: string[] = []) {
    if (client.config.chatWoot && !client._chatWootClient)
      client._chatWootClient = new chatWootClient(
        client.config.chatWoot,
        client.session,
        allowedUrls
      );
    return client._chatWootClient;
  }

  async createSessionUtil(
    req: any,
    clientsArray: any,
    session: string,
    res?: any
  ) {
    // Resolved once this attempt has taken ownership of the slot, so the catch
    // at the bottom can tell whether the client it is about to touch is still
    // its own. `client` itself is declared inside the try and is out of scope
    // there, which is why the old catch had to re-resolve it through
    // getClient() — and why it could not tell a superseded attempt apart.
    // Upstream 2.10.52: a name is a folder under customUserDataDir.
    if (!/^[A-Za-z0-9_-]+$/.test(session)) {
      req.logger.error(new Error('Invalid session name'));
      return;
    }
    let ownClient: any = null;
    try {
      let client = this.getClient(session) as any;
      if (client.status != null && client.status !== 'CLOSED') {
        // Silent until now, and the silence is most of why the deadlock below
        // was so hard to see: this returns without starting anything while
        // startSession() still answers HTTP 200, so WinZapp logs "Sent
        // auto-start session command" every 30 s for a session that no code
        // path is ever going to start.
        req.logger?.info?.(
          `[${session}] start-session ignored: status is ${client.status}, ` +
            `not CLOSED — another attempt owns this session.`
        );
        return;
      }
      ownClient = client;
      // The client object outlives a failed start, so an attempt is told from
      // the next one by its number: a browser left over from it must not show
      // its QR code, or its state, as the newer one's.
      const attempt = (client._startAttempt = (client._startAttempt || 0) + 1);
      // ERROR is what a failed cleanupSession() leaves on this same object: the
      // session was being closed.
      const isOver = () =>
        client._startAttempt !== attempt ||
        client.status === 'ERROR' ||
        (clientsArray[session] !== undefined && clientsArray[session] !== client);
      client.status = 'INITIALIZING';
      (client as any).syncing = false;
      client.config = req.body;

      const tokenStore = new Factory();
      const myTokenStore = tokenStore.createTokenStory(client);
      const tokenData = await myTokenStore.getToken(session);

      // we need this to update phone in config every time session starts, so we can ask for code for it again.
      //
      // WinZapp patch: only rewrite the token when we actually read one back.
      // Upstream writes `tokenData ?? {}`, so ANY failure to read the stored
      // token — a transient fs error, a file still locked by a previous
      // instance that was force-killed, a partially-written JSON — is
      // immediately made permanent by overwriting it with an empty object.
      // The saved WhatsApp Web credentials are then gone for good and the next
      // start looks like a logout, even though the phone still lists the linked
      // device. Reading nothing is not a reason to destroy what is on disk.
      if (tokenData) {
        await myTokenStore.setToken(session, tokenData);
      } else {
        req.logger?.warn?.(
          `[${session}] Token store returned no data — leaving the stored token untouched.`
        );
      }

      this.startChatWootClient(
        client,
        req.serverOptions.chatwoot?.allowedUrls || []
      );

      if (req.serverOptions.customUserDataDir) {
        req.serverOptions.createOptions.puppeteerOptions = Object.assign(
          { protocolTimeout: 300000 },
          req.serverOptions.createOptions.puppeteerOptions || {},
          { userDataDir: req.serverOptions.customUserDataDir + session }
        );
      } else {
        req.serverOptions.createOptions.puppeteerOptions = Object.assign(
          { protocolTimeout: 300000 },
          req.serverOptions.createOptions.puppeteerOptions || {}
        );
      }

      // Best-effort kill for the shouldClose branches below. `wppClient` is
      // only assigned once `create()` actually returns — catchLinkCode/
      // catchQR/statusFind run synchronously *during* create() itself
      // (before that assignment), so referencing `wppClient` there is a
      // temporal-dead-zone ReferenceError, silently swallowed by their
      // existing `try { wppClient.close() } catch {}`. This has the same
      // problem and stays wrapped for the same reason, but tries the
      // precise process-tree kill first and only falls back to the
      // userDataDir scan when no live page/pid is reachable yet.
      const killBrowserOrFallback = () => {
        // Refuse the userDataDir fallback once this create() has been
        // superseded. That scan kills whatever browser currently holds the
        // profile, and after a takeover that is somebody else's — measured
        // live, and it cost a working session:
        //
        //   03:55:50  Connected / inChat        (restored profile, syncing)
        //   03:56:01  Auth probe has failed for 30s straight — giving up
        //   03:56:02  shouldClose detected in statusFind. Force-killing browser.
        //   03:56:02  browserClose
        //
        // The 30 s auth-probe bound belonged to a create() started 45 s
        // earlier against the *broken* profile. While it was still counting,
        // WinZapp restored the profile and the health poll started a second
        // session that connected and began syncing. The old create() then
        // timed out, could not reach its own page (`wppClient` is still in the
        // temporal dead zone during create(), which is why the fallback exists
        // at all), and killed the profile's browser by directory — the new
        // one. WhatsApp logged that session out on the next load, and the
        // once-per-launch profile recovery had already been spent.
        //
        // A precise kill stays unconditional: if forceKillBrowserProcess()
        // can reach this create()'s own page, it is killing its own browser
        // and cannot touch a successor.
        let killed = false;
        try {
          killed = forceKillBrowserProcess(wppClient?.page, req.logger);
        } catch (e) {}
        if (killed) return;
        const current: any = clientsArray[session];
        if (current && current !== client) {
          req.logger.warn(
            `[${session}] not killing the browser by userDataDir: this session ` +
              `start was superseded by a newer one, which owns that profile now.`
          );
          return;
        }
        forceKillByUserDataDir(`userDataDir/${session}`, req.logger);
      };

      // Same reasoning for the slot itself: clearing it would drop a
      // successor's client, leaving the session unreachable while its browser
      // keeps running.
      const clearSessionSlotIfStillOurs = () => {
        if (clientsArray[session] === undefined || clientsArray[session] === client) {
          clientsArray[session] = undefined;
        }
      };

      // Wrapped in a thunk purely so the stale-profile recovery below can call
      // it twice. See launchWithStaleBrowserRecovery() for why that exists.
      const launchWppClient = () => {
        if (prepareLinuxCallAudioEnvironment(session, req.logger)) {
          const puppeteerOptions = req.serverOptions.createOptions.puppeteerOptions || {};
          // Puppeteer passes `puppeteerOptions.env` verbatim when it exists;
          // changing process.env after server startup is therefore not enough.
          // Bind this account's Chrome explicitly to its PulseAudio devices.
          req.serverOptions.createOptions.puppeteerOptions = {
            ...puppeteerOptions,
            env: {
              ...process.env,
              ...(puppeteerOptions.env || {}),
              PULSE_SERVER: process.env.PULSE_SERVER,
              PULSE_SOURCE: process.env.PULSE_SOURCE,
              PULSE_SINK: process.env.PULSE_SINK,
            },
          };
        }
        return create(
        Object.assign(
          {},
          { tokenStore: myTokenStore },
          client.config.proxy
            ? {
                proxy: {
                  url: client.config.proxy?.url,
                  username: client.config.proxy?.username,
                  password: client.config.proxy?.password,
                },
              }
            : {},
          req.serverOptions.createOptions,
          {
            session: session,
            phoneNumber: client.config.phone ?? null,
            deviceName:
              client.config.phone == undefined // bug when using phone code this shouldn't be passed (https://github.com/wppconnect-team/wppconnect-server/issues/1687#issuecomment-2099357874)
                ? client.config?.deviceName ||
                  req.serverOptions.deviceName ||
                  'WppConnect'
                : undefined,
            poweredBy:
              client.config.phone == undefined // bug when using phone code this shouldn't be passed (https://github.com/wppconnect-team/wppconnect-server/issues/1687#issuecomment-2099357874)
                ? client.config?.poweredBy ||
                  req.serverOptions.poweredBy ||
                  'WPPConnect-Server'
                : undefined,
            catchLinkCode: (code: string) => {
              if (isOver()) return;
              if ((client as any).shouldClose) {
                req.logger.info(
                  `[${session}] shouldClose detected in catchLinkCode. Force-killing browser.`
                );
                killBrowserOrFallback();
                clearSessionSlotIfStillOurs();
                return;
              }
              this.exportPhoneCode(req, client.config.phone, code, client, res);
            },
            // Not a WPPConnect option — WinZapp's own host.layer.js patch reads
            // it off `this.options` (create() spreads the caller's options into
            // the Whatsapp instance verbatim, so an unknown key survives). See
            // client/core/wppconnect_host_layer_patch.py: checkQrCode v4
            // introduced it, and on wppconnect >= 2.3.2 it is loginByCode and
            // the two link-code hooks that call it, since that runtime mints
            // the code from there rather than from checkQrCode.
            catchLinkCodeError: (failure: {
              name?: string;
              message?: string;
              session?: string;
              attempt?: number;
              retryInSeconds?: number;
              rateLimited?: boolean;
              stack?: string;
              details?: Record<string, string>;
            }) => {
              if (isOver() || (client as any).shouldClose) return;
              this.exportPhoneCodeError(
                req,
                client.config.phone,
                failure,
                client
              );
            },
            catchQR: (
              base64Qr: any,
              asciiQR: any,
              attempt: any,
              urlCode: string
            ) => {
              if (isOver()) return;
              if ((client as any).shouldClose) {
                req.logger.info(
                  `[${session}] shouldClose detected in catchQR. Force-killing browser.`
                );
                killBrowserOrFallback();
                clearSessionSlotIfStillOurs();
                return;
              }
              this.exportQR(req, base64Qr, urlCode, client, res);
            },
            onLoadingScreen: (percent: string, message: string) => {
              req.logger.info(`[${session}] ${percent}% - ${message}`);
            },
            statusFind: (statusFind: StatusFind) => {
              if (isOver()) return;
              // wppconnect emits disconnectedMobile ~1s after "Session Unpaired"
              // on a fresh, never-paired page. Before the runtime is attached
              // (wppClient merged into `client` below) there is nothing to
              // disconnect, and recording it as the session status would
              // reach WinZapp's REST poll as a lost phone. Upstream
              // wppconnect-server 2.10.62 ignores it the same way.
              if (
                statusFind === StatusFind.disconnectedMobile &&
                typeof client.close !== 'function'
              ) {
                req.logger.info(
                  `[${session}] Ignoring disconnectedMobile before the session is ready`
                );
                return;
              }
              try {
                if ((client as any).shouldClose) {
                  req.logger.info(
                    `[${session}] shouldClose detected in statusFind. Force-killing browser.`
                  );
                  killBrowserOrFallback();
                  clearSessionSlotIfStillOurs();
                  return;
                }
                eventEmitter.emit(
                  `status-${client.session}`,
                  client,
                  statusFind
                );
                const statusPayload = {
                  status: statusFind,
                  session: client.session,
                };
                // Deliberately NOT forwarded over Socket.IO as 'status-find'.
                //
                // WinZapp registers a listener for that event
                // (websocket_client.py's on_wpp_status_find), and that handler
                // treats a single `disconnectedMobile` or `notLogged` as a
                // permanent logout: it calls _handle_logout() →
                // _reset_credentials_and_show_pairing(), which wipes the
                // WA_token, drops `paired`, and runs clear_local_data() over
                // the whole local database. One event, no confirmation — none
                // of the safeguards main.py's _act_on_unlink_decision() applies
                // (never before the session has connected this run, several
                // consecutive strikes spaced by real wall-clock time, and a
                // _still_linked_on_server() probe that must positively answer
                // "no linked phone" before anything is wiped) are on that path.
                //
                // But `disconnectedMobile` does not mean "unlinked". WPPConnect
                // documents it as "Client has disconnected to the mobile
                // device" — the phone became unreachable, which is routine
                // (dead battery, no signal, the machine sleeping). `notLogged`
                // is the one that means "scan the QR code again".
                //
                // Before this emit existed nothing published 'status-find' over
                // Socket.IO (only the webhook below), so that handler was dead
                // code and the mismatch was harmless. Adding the emit armed it,
                // and forced re-pairings started being reported. The status
                // still reaches WinZapp truthfully through `client.status`
                // below, which routes it via the REST poll into the guarded
                // path instead. Re-add this line only together with a fix for
                // on_wpp_status_find()'s own classification.
                // The stored login was accepted: from here to CONNECTED the
                // page is catching up with what it missed, minutes after a
                // long time unused, and the status stays INITIALIZING.
                // status-session says so, or WinZapp reads a working account
                // as a dropped one.
                if (statusFind === StatusFind.isLogged) {
                  (client as any).syncing = true;
                }
                // The phone accepted the pairing and WhatsApp Web confirmed the
                // login. session-logged can still be minutes away (or never
                // come, macOS report 2026-11-24), and until it does the client
                // holds paired=False — so a relaunch read this session as an
                // unfinished pairing and discarded a device the phone lists as
                // linked. Tell it now; it keeps the session on that word.
                if (statusFind === StatusFind.qrReadSuccess) {
                  req.io.emit('pairing-accepted', { session: client.session });
                }
                if (
                  statusFind === StatusFind.disconnectedMobile ||
                  statusFind === StatusFind.notLogged
                ) {
                  (client as any)._markedConnected = false;
                  client.status = statusFind;
                  client.qrcode = null;
                }
                if (statusFind === StatusFind.autocloseCalled) {
                  client.status = 'CLOSED';
                  client.qrcode = null;
                  // During initialization `client` is a plain state object with
                  // no close(); calling it threw and skipped the webhook below.
                  if (typeof client.close === 'function') client.close();
                  clientsArray[session] = undefined;
                }
                callWebHook(client, req, 'status-find', statusPayload);
                req.logger.info(statusFind + '\n\n');
              } catch (error) {}
            },
          }
        )
      );
      };

      const wppClient = await launchWithStaleBrowserRecovery(
        launchWppClient,
        `userDataDir/${session}`,
        session,
        req.logger,
        path.resolve(
          req.serverOptions.customUserDataDir
            ? req.serverOptions.customUserDataDir + session
            : `userDataDir/${session}`
        )
      );

      // Poll every 2s: if shouldClose was set while create() is blocked, close browser immediately
      const shouldClosePoller = setInterval(() => {
        if ((client as any).shouldClose) {
          req.logger.info(
            `[${session}] shouldClose detected by poller. Force-killing browser.`
          );
          clearInterval(shouldClosePoller);
          killBrowserOrFallback();
          clearSessionSlotIfStillOurs();
        }
      }, 2000);

      if (clientsArray[session] && (clientsArray[session] as any).shouldClose) {
        clearInterval(shouldClosePoller);
        req.logger.info(
          `[${session}] Session was closed during initialization. Terminating browser.`
        );
        try {
          await wppClient.close();
        } catch (e) {}
        clientsArray[session] = undefined;
        if (res && !res.headersSent) {
          res.status(200).json({
            status: false,
            message: 'Session closed during initialization',
          });
        }
        return;
      }
      clearInterval(shouldClosePoller);

      // The session was closed, or started again, while this browser was
      // opening: it must neither come back to life nor take the newer one's
      // place. Its own browser is the only one closed here.
      if (clientsArray[session] !== client || client.status === 'ERROR') {
        req.logger?.warn?.(
          `[${session}] this start was cancelled or superseded — closing its browser.`
        );
        try {
          await wppClient.close();
        } catch (e) {}
        if (res && !res.headersSent) {
          res.status(200).json({
            status: false,
            message: 'Session closed during initialization',
          });
        }
        return;
      }

      client = clientsArray[session] = Object.assign(wppClient, client);
      // or the catch below no longer knows its own session, and leaves it at
      // INITIALIZING for good
      ownClient = client;
      if (client.page) {
        client.page.on('console', (msg: any) => {
          const text = msg.text();
          if (text.includes('[browser-evaluate]')) {
            req.logger.info(text);
          }
        });
        // The shim lives on a prototype inside the page, so it dies with every
        // WhatsApp Web reload (and wa-js is re-injected fresh each time).
        // Re-install on load as well as right now, or the first reload
        // silently brings the id-less messages back.
        client.page.on('load', () => {
          restoreMsgKeySerialized(client.page, req.logger, session);
          restoreStatusSender(client.page, req.logger, session);
          // The permission grant survives a navigation (it is stored on the
          // browser context), but the bucket request does not — persist() has
          // to be asked again by the new document, so re-run the whole thing.
          grantPersistentStorage(client.page, req.logger, session);
          // The Python-owned call audio bridge lives in the page context and
          // therefore has to be recreated after every WhatsApp Web reload.
          ensureCallMediaBridge(client, req.io, req.logger);
          // Warm the lazy WhatsApp VoIP backend after each page reload. This is
          // deliberately fire-and-forget: normal messaging startup must never
          // depend on the private calling backend becoming available.
          setTimeout(() => {
            void warmCallVoipRuntime(client, req.logger);
          }, 1200);
        });
        await restoreMsgKeySerialized(client.page, req.logger, session);
        await restoreStatusSender(client.page, req.logger, session);
        await grantPersistentStorage(client.page, req.logger, session);
        await ensureCallMediaBridge(client, req.io, req.logger);
      }
      await this.start(req, client);
      // WhatsApp's VoIP bundle is lazy. Preload it while the session is idle so
      // accepting an incoming call does not have to win the initialization race.
      void warmCallVoipRuntime(client, req.logger);

      // Registering a listener is local to this process: none of them asks the
      // page anything. An isConnected() before each, as upstream once had, threw
      // while the page was reloading and left the session without every listener
      // after it: no reactions, poll votes or list changes until the next start.
      if (req.serverOptions.webhook.onParticipantsChanged) {
        await this.onParticipantsChanged(req, client);
      }

      if (req.serverOptions.webhook.onReactionMessage) {
        await this.onReactionMessage(client, req);
      }

      if (req.serverOptions.webhook.onRevokedMessage) {
        await this.onRevokedMessage(client, req);
      }

      if (req.serverOptions.webhook.onPollResponse) {
        await this.onPollResponse(client, req);
      }
      if (req.serverOptions.webhook.onLabelUpdated) {
        await this.onLabelUpdated(client, req);
      }
    } catch (e) {
      req.logger.error(e);
      // A create() that threw owns no browser: whatever went wrong, this
      // attempt is over. Leaving the status at INITIALIZING is not neutral,
      // it is permanent — and it takes the whole account offline in silence.
      // createSessionUtil() returns early for any status other than CLOSED
      // (right at the top of this method), and WinZapp's health checker skips
      // /start-session for every "active" state, so after one failed start
      // neither side ever starts a session again. Upstream reset the status
      // only for a TimeoutError, which covers exactly one of the ways create()
      // can fail.
      //
      // Measured on 2026-09-09: a start-session that raced a profile restore
      // failed with `The browser is already running for <userDataDir>` — an
      // Error, not a TimeoutError, so the old branch did not fire. The
      // recovery finished 6 s later and put a profile back that had
      // authenticated fine hours earlier, and there was nothing left able to
      // start it. status-session answered INITIALIZING for the rest of the
      // process's life, with no chrome.exe in existence, while /start-session
      // kept returning 200 and launching nothing. Only closing the app cleared
      // it, because the wedged status lives in this process's memory.
      //
      // Two conditions, both load-bearing:
      //
      // * the slot must still hold OUR client. A create() superseded by a
      //   newer one must never write CLOSED over the successor's status, or
      //   the next /start-session launches a duplicate Chrome onto a profile a
      //   live session is using — the same failure killBrowserOrFallback()
      //   above refuses the userDataDir scan for, and it cost a working
      //   session once already.
      // * the status must still be INITIALIZING. Anything else means something
      //   already promoted this session to a real state, and the throw came
      //   from one of the webhook wirings that run past this.start(); reporting
      //   a connected session as CLOSED would hand it the same duplicate
      //   launch.
      const failed: any = ownClient;
      if (
        failed &&
        clientsArray[session] === failed &&
        failed.status === 'INITIALIZING'
      ) {
        if (typeof failed.close === 'function') {
          // The browser had opened. Its object must not stay in the slot: the
          // next start copies what is there over the new browser's, page
          // included, and every call would go to the dead one. Until it is
          // closed the status stays, so no other start opens the same profile.
          // What is left is a session never started (getClient()): one with a
          // status and no page makes closeAllSessions() refuse a backup.
          failed._startAttempt += 1;       // what it still shows is nobody's
          await closeFailedBrowser(failed, req.logger);
          // closed meanwhile, for good or not (ERROR, see isOver())
          if (clientsArray[session] !== failed || failed.status === 'ERROR') return;
          clientsArray[session] = { status: null, session } as any;
        } else {
          failed.status = 'CLOSED';
          failed.qrcode = null;
        }
        req.logger?.warn?.(
          `[${session}] session start failed before it reached a real state — ` +
            `status reset so the next /start-session can run.`
        );
      }
    }
  }

  async opendata(req: Request, session: string, res?: any) {
    // Upstream 2.10.56: no new start while a session backup or restore owns
    // the profile directories. Kept here, outside createSessionUtil(), so the
    // ownership logic in that method stays as it was.
    const releaseStart = tryBeginSessionStart();
    if (!releaseStart) {
      req.logger.info('Session start skipped: backup or restore in progress');
      const response = res as any;
      if (response && !response.headersSent && !response._headerSent) {
        response.status(503).json({
          status: false,
          message: 'Session backup or restore is in progress. Try again later.',
        });
      }
      return;
    }
    try {
      await this.createSessionUtil(req, clientsArray, session, res);
    } finally {
      releaseStart();
    }
  }

  exportPhoneCode(
    req: any,
    phone: any,
    phoneCode: any,
    client: WhatsAppServer,
    res?: any
  ) {
    if ((client as any).shouldClose) return;
    eventEmitter.emit(`phoneCode-${client.session}`, phoneCode, client);

    Object.assign(client, {
      status: 'PHONECODE',
      phoneCode: phoneCode,
      phone: phone,
    });

    req.io.emit('phoneCode', {
      data: phoneCode,
      phone: phone,
      session: client.session,
    });

    callWebHook(client, req, 'phoneCode', {
      phoneCode: phoneCode,
      phone: phone,
      session: client.session,
    });

    if (res && !res._headerSent)
      res.status(200).json({
        status: 'phoneCode',
        phone: phone,
        phoneCode: phoneCode,
        session: client.session,
      });
  }

  /**
   * Report a failed pairing-code request to the client.
   *
   * WhatsApp can refuse to issue a link-by-code — CompanionHelloError is the
   * one seen in practice — while the session itself stays perfectly healthy
   * and goes on rotating auth codes. Before this the failure never left the
   * Node process: host.layer.js logged it and the browser quietly retried,
   * while the Python side sat out its full 90-second phoneCode timeout and
   * then reported the generic "no pairing code received", leaving the person
   * trying to pair with nothing to act on.
   *
   * Deliberately does NOT touch client.status, close the session, or answer
   * `res`: checkQrCode()'s retry is still live and a later attempt may well
   * succeed, and /start-session has long since responded. This is a
   * notification, not a terminal state.
   */
  exportPhoneCodeError(
    req: any,
    phone: any,
    failure: {
      name?: string;
      message?: string;
      attempt?: number;
      retryInSeconds?: number;
      rateLimited?: boolean;
      stack?: string;
      details?: Record<string, string>;
    },
    client: WhatsAppServer
  ) {
    if ((client as any).shouldClose) return;

    const name = failure?.name || 'Error';
    const message = failure?.message || '';
    // attempt/retryInSeconds come from host.layer.js's backoff. Forwarded
    // rather than dropped: a log line saying which attempt this was and when
    // the next one is due is most of what makes a failing pairing run
    // diagnosable after the fact.
    const attempt = failure?.attempt;
    const retryInSeconds = failure?.retryInSeconds;
    // Set by the host.layer.js patch when WhatsApp answered rate-overlimit
    // (429) — checkQrCode on wppconnect <= 2.3.1, loginByCode on 2.3.2. The
    // quota is per phone number and lives on WhatsApp's side, so it outlives
    // this session and this process — which is why the first pairing code
    // after a dropped session fails and the second one works. Forwarded so
    // the client can say that instead of showing "CompanionHelloError".
    const rateLimited = failure?.rateLimited === true;

    req.logger?.warn(
      `[${client.session}] pairing code request failed: ${name}: ${message}` +
        (attempt ? ` (attempt ${attempt}, next retry in ${retryInSeconds}s)` : '')
    );

    // WhatsApp Web's own bundle throws this from inside the page, and its class
    // name ("CompanionHelloError") is all that survived to here before. The
    // page-context stack is the only thing that names the Meta module that
    // threw, and any extra own property on the error is the only place a
    // server refusal code could be hiding — both are logged in full because
    // there is nowhere else to get them from.
    if (failure?.stack) {
      req.logger?.warn(
        `[${client.session}] pairing code failure stack: ${failure.stack}`
      );
    }
    if (failure?.details && Object.keys(failure.details).length) {
      req.logger?.warn(
        `[${client.session}] pairing code failure details: ` +
          JSON.stringify(failure.details)
      );
    }

    const payload = {
      name: name,
      message: message,
      phone: phone,
      session: client.session,
      attempt: attempt,
      retryInSeconds: retryInSeconds,
      rateLimited: rateLimited,
      stack: failure?.stack || '',
      details: failure?.details || {},
    };

    req.io.emit('phoneCodeError', payload);
    callWebHook(client, req, 'phoneCodeError', payload);
  }

  exportQR(
    req: any,
    qrCode: any,
    urlCode: any,
    client: WhatsAppServer,
    res?: any
  ) {
    if ((client as any).shouldClose) return;
    eventEmitter.emit(`qrcode-${client.session}`, qrCode, urlCode, client);
    Object.assign(client, {
      status: 'QRCODE',
      qrcode: qrCode,
      urlcode: urlCode,
    });

    qrCode = qrCode.replace('data:image/png;base64,', '');
    const imageBuffer = Buffer.from(qrCode, 'base64');

    req.io.emit('qrCode', {
      data: 'data:image/png;base64,' + imageBuffer.toString('base64'),
      session: client.session,
    });

    callWebHook(client, req, 'qrcode', {
      qrcode: qrCode,
      urlcode: urlCode,
      session: client.session,
    });
    if (res && !res._headerSent)
      res.status(200).json({
        status: 'qrcode',
        qrcode: qrCode,
        urlcode: urlCode,
        session: client.session,
      });
  }

  async onParticipantsChanged(req: any, client: any) {
    await client.onParticipantsChanged((message: any) => {
      callWebHook(client, req, 'onparticipantschanged', message);
    });
  }

  async start(req: Request, client: WhatsAppServer) {
    // Register the state listener FIRST so a CONNECTED event that arrives while
    // we retry isConnected() below is never lost (GPT r1 #1). The event is the
    // authority; the isConnected() retry is only a fallback for the case where
    // the page was already connected before the listener was attached.
    await this.checkStateSession(client, req);
    // Wire message/ack/presence listeners now, before the retry loop's early
    // returns, so they're attached no matter how finalization resolves.
    await this.wireListeners(req, client);

    // isConnected() runs a WAPI (wa-js) function inside the page. Right after a
    // WhatsApp Web (re)load wa-js may not be injected yet, so the call throws
    // "WAPI is not defined". The old code (a) treated ANY non-throw as CONNECTED
    // (ignoring the boolean) and (b) let that transient error fall into catch
    // and skip status=CONNECTED entirely, leaving the session stuck reporting
    // INITIALIZING forever even though it connected seconds later. Bounded retry
    // until wa-js answers, and only accept an explicit `true`.
    //
    // Bounded by wall clock rather than by attempt count, and each probe is
    // raced against what is left of the budget. `attempts * sleep` was a fair
    // estimate of the total while isConnected() answered straight away;
    // wppconnect 2.3.2 made it await waitForPageLoad(), which sits on
    // puppeteer's default 30s timeout waiting for WPP.isReady — so on a page
    // that loads but never becomes ready one attempt cost ~30s and the loop
    // ran for ~10 minutes, with everything registered after start()
    // (onParticipantsChanged / onReactionMessage / onRevokedMessage /
    // onPollResponse, back in createSessionUtil()) waiting behind all of it.
    // message/ack/presence are safe either way: wireListeners() runs above
    // this loop, deliberately.
    const RETRY_WINDOW_MS = 10000; // ~10s total; a warning, never a disconnect proof
    const deadline = Date.now() + RETRY_WINDOW_MS;
    for (let attempt = 1; Date.now() < deadline; attempt++) {
      // With a sliver of the window left, probeIsConnected() would resolve its
      // own timer immediately and answer undefined: an attempt spent on
      // nothing that still leaves one more isConnected() pending in the page.
      if (deadline - Date.now() < 250) break;
      try {
        const connected = await probeIsConnected(
          client,
          deadline - Date.now()
        );
        if (connected === true) {
          // Only promote if the state listener hasn't already moved us to a
          // newer terminal state (UNPAIRED/TIMEOUT/etc). The event wins.
          if (PRE_CONNECTED_STATUSES.has(client.status)) {
            this.markConnected(client, req);
          }
          return;
        }
        // isConnected() returned false: page reachable but not logged in yet.
        // Keep polling; a real login will flip it or the state event will fire.
      } catch (error) {
        // "WAPI is not defined" is an initialization race, NOT a session error.
        // Do not emit session-error for it; just wait for wa-js to load.
        req.logger.info(
          `[${client.session}] isConnected() not ready yet (attempt ${attempt})`
        );
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    // Retry window elapsed without a positive isConnected(). This is only a
    // warning: the onStateChange listener stays armed and will still promote to
    // CONNECTED (or a terminal state) whenever WhatsApp Web reports it.
    req.logger.info(
      `[${client.session}] isConnected() did not confirm within retry window — ` +
        `relying on onStateChange (session may still come up).`
    );
  }

  /**
   * Register message/ack/presence listeners. Split out of start() so the
   * isConnected() retry loop cannot delay or skip them — they must be wired
   * regardless of how connection finalization resolves.
   */
  async wireListeners(req: Request, client: WhatsAppServer) {
    // VoIP ringing is time-sensitive. Install this first so message history,
    // presence subscriptions, and unread synchronization cannot delay or
    // swallow the incoming-call notification.
    installCallPageHooks(client, req.logger);
    await this.onIncomingCallDirect(client, req);
    await this.listenMessages(client, req);

    if (req.serverOptions.webhook.listenAcks) {
      await this.listenAcks(client, req);
    }

    if (req.serverOptions.webhook.onPresenceChanged) {
      installContactPresenceBridge(client, req);
      // The upstream registration waits for all chat subscriptions. A slow or
      // rejected one must not prevent our field bridge or later listeners.
      void this.onPresenceChanged(client, req).catch(() =>
        req.logger.warn('[onPresenceChanged] legacy listener registration failed')
      );
      await this.onGroupPresenceBridge(client, req);
    }

    await this.onUnreadCountChanged(client, req);
    await installAnnouncementReplyBridge(client, req.io, req.logger);
    await installChannelsWatchBridge(client, req.io, req.logger);
    await installChatClearedBridge(client, req.io, req.logger);
    await installMessageStarBridge(client, req.io, req.logger);
    await installMessageDeleteBridge(client, req.io, req.logger);
    await installChatSettingsBridge(client, req.io, req.logger);
    await installChatTimerBridge(client, req.io, req.logger);
    await installMediaReuploadBridge(client, req.io, req.logger);
    await installMessagePinBridge(client, req.io, req.logger);
    await installChatDeletedBridge(client, req.io, req.logger);
    await installGroupMetadataBridge(client, req.io, req.logger);
    await installContactStateBridge(client, req.io, req.logger);
    await installProfilePictureBridge(client, req.io, req.logger);
    await installBlockStateBridge(client, req.io, req.logger);
    await installPrivacyEventsBridge(client, req.io, req.logger);
    await installEventsWatchBridge(client, req.io, req.logger);
    await installCallParticipantsBridge(client, req.io, req.logger);
  }

  /**
   * WinZapp patch: forward WA-JS's own `chat.unread_count_changed` event
   * (fired whenever a chat's unread count changes for ANY reason — including
   * the user reading it on their phone or another linked device) to
   * WinZapp's client as a `chats-update` socket event.
   *
   * There is no wppconnect-server webhook/event wrapper for this — every
   * other onXxx() in this file (onReactionMessage, onPollResponse, ...)
   * relies on an ExposedFn binding wppconnect's own page-injection code sets
   * up ahead of time, and this event has none. `page.exposeFunction()`
   * needs no such prior wiring: it lets Node register a callback directly
   * invocable from the page, so a small `WPP.on(...)` installed here is
   * self-contained. Without this, WinZapp's own `on_chats_update` handler
   * (which already exists client-side and does exactly the right thing)
   * never received a single event — a chat read on the phone stayed shown
   * as unread in WinZapp until the user happened to open it there too.
   *
   * `WPP.on` lives on the page and is re-injected fresh on every WhatsApp
   * Web reload, same as the msgKey._serialized shim above — re-install on
   * 'load' too, or the first reload silently drops this listener.
   *
   * The install itself polls (same setInterval pattern as the
   * MsgKey._serialized/status-sender shims above), instead of trusting the
   * single attempt the first version of this patch made: wireListeners()
   * runs before isConnected() is confirmed, so window.WPP routinely isn't
   * injected yet at that point, and WhatsApp Web's SPA never fires a second
   * 'load' once connected — so a failed first try used to mean the listener
   * never existed for the rest of the session. Measured live: zero
   * chats-update events for unreadCount over 24+ minutes of active message
   * traffic with the single-attempt version.
   */
  async onUnreadCountChanged(client: WhatsAppServer, req: Request) {
    try {
      await client.page.exposeFunction(
        '__winzappOnUnreadChanged',
        (chatId: string, unreadCount: number, previousUnreadCount: number | null) => {
          req.io.emit('chats-update', {
            data: [{ remoteJid: chatId, unreadCount, previousUnreadCount }],
            session: client.session,
          });
        }
      );
    } catch (e) {
      // exposeFunction throws if a prior session already registered this
      // name on the same page (e.g. a reconnect reusing the browser) —
      // harmless, the existing binding still works.
    }

    const installListener = () => {
      client.page
        .evaluate(() => {
          // Everything in here is wrapped, and the "installed" flag is only
          // set once WPP.on() has actually returned: `WPP.on` is foreign,
          // minified code that can throw even once the `!WPP.on` guard has
          // passed (wa-js present, emitter not bootstrapped). Marking the
          // context as installed first would leave it permanently claiming a
          // listener it never registered, and letting the throw escape is
          // worse still — on the first attempt it rejects the whole evaluate
          // so the retry below is never even scheduled, and from inside the
          // retry it skips clearInterval(), leaving a timer firing every 500ms
          // for the life of the page. Same shape as restoreStatusSender above,
          // for the same reason.
          const install = () => {
            try {
            const WPP = (window as any).WPP;
            if (!WPP || !WPP.on) return false;
            if ((window as any).__winzappUnreadListenerInstalled) return true;
            WPP.on('chat.unread_count_changed', (evt: any) => {
              try {
              const chatId = evt?.chat?.id?._serialized || evt?.chat?.id;
              if (!chatId) return;
                  // The count this chat held BEFORE the change, forwarded so the
                  // client can tell a real read apart from a meaningless zero.
                  // A chat merely being loaded into the Store reports unreadCount=0
                  // with nothing behind it, and is indistinguishable from "the user
                  // just read this chat on their phone" unless you know whether the
                  // count actually fell from something.
                  //
                  // Measured against a live session: the field really is a plain
                  // number, matching wa-js's own typing. Three consecutive messages
                  // in one group came through as unreadCount 1/2/3 with
                  // previousUnreadCount 0/1/2 — tracking exactly one step behind.
                  // The suspicion it might be Backbone's options object (wa-js
                  // emits it straight from the Store's `change:unreadCount`
                  // callback, whose third argument is options in every other
                  // handler of that shape) did not hold. The `.previous()` fallback
                  // stays anyway: it costs nothing, and it is what keeps this
                  // working if a future wa-js changes the payload — silently, since
                  // nothing else here would notice. Neither being a number sends
                  // null, and the client then keeps its own conservative count.
                  // Deriving `previous` must never be able to suppress the event
                  // itself: the unread count is the payload that matters and the
                  // previous value is an extra, so it is computed defensively and
                  // the emit happens regardless. Reading `.previous` off a Store
                  // model is a property access on foreign, minified code that can
                  // throw or be a getter with side effects, and a throw anywhere in
                  // this callback silently takes the whole listener down — the
                  // client then stops being told about unread counts at all, with
                  // nothing in any log to say so. Measured, not hypothetical: an
                  // earlier version of this block computed `previous` inline and
                  // the chats-update stream stopped dead.
              let previous: any = null;
              try {
                const raw = evt?.previousUnreadCount;
                if (typeof raw === 'number') {
                  previous = raw;
                } else if (typeof evt?.chat?.previous === 'function') {
                  const p = evt.chat.previous('unreadCount');
                  previous = typeof p === 'number' ? p : null;
                }
              } catch (e) {
                previous = null;
              }
              (window as any).__winzappOnUnreadChanged(chatId, evt.unreadCount, previous);
              } catch (e) {
                // Anything unexpected in here costs at most this one event.
                // Never the listener: WhatsApp Web's own objects are foreign
                // and minified, and losing this stream means unread counts
                // silently stop updating everywhere in the app.
              }
            });
            (window as any).__winzappUnreadListenerInstalled = true;
            return true;
            } catch (e) {
              return false;
            }
          };
          if (install()) return 'installed';
          // wa-js is injected asynchronously, so the first try above usually
          // finds no window.WPP at all — poll instead of giving up, exactly
          // like the MsgKey._serialized and status sender shims. See this
          // method's own doc comment for why a single attempt was never
          // enough here.
          // One timer per page, and it settles exactly once — neither of which
          // clearInterval() can be trusted to deliver here.
          //
          // Measured on a user's session: a SINGLE scheduled installer logged
          // "installed after 0 retries" every 500ms for three minutes and ten
          // seconds, stopping only when the session was torn down. One timer,
          // 364 lines. So the `if` body ran 364 times, which means
          // clearInterval(timer) ran 364 times and did not stop it. The likely
          // reason is that WhatsApp Web wraps setInterval for its own
          // scheduler and returns a handle the native clearInterval does not
          // recognise — but the fix must not depend on knowing that, because
          // whatever the cause, a page.evaluate'd loop running at 2 Hz inside
          // WhatsApp Web is not something to leave to a call that has already
          // been observed to fail.
          //
          // `settled` closes over this one timer, so the callback becomes a
          // bare return the moment its work is done. The interval may keep
          // ticking; it can no longer do anything or say anything.
          const w = window as any;
          if (w.__winzappUnreadListenerScheduled) {
            // A second installer would stack a second uncancellable timer on
            // top of the first. page.on('load') can fire this repeatedly.
            return 'already scheduled';
          }
          w.__winzappUnreadListenerScheduled = true;
          let tries = 0;
          let settled = false;
          const timer = setInterval(() => {
            if (settled) return;
            if (install() || ++tries > 60) {
              settled = true;
              w.__winzappUnreadListenerScheduled = false;
              try {
                clearInterval(timer);
              } catch (e) {
                /* see above — the timer is disarmed by `settled` regardless */
              }
              // The evaluate below can only ever log 'scheduled' — it returns
              // long before this loop resolves — so without this line the log
              // cannot tell "installed three seconds later" apart from "gave
              // up after 30s and this session will never see an unread event",
              // which is exactly the blind spot that let the single-attempt
              // version go unnoticed for 24 minutes. The page console is
              // already bridged into log.log for anything tagged
              // '[browser-evaluate]' (see the page.on('console') handler where
              // the client is created).
              console.log(
                (window as any).__winzappUnreadListenerInstalled
                  ? `[browser-evaluate] onUnreadCountChanged listener: installed after ${tries} retries`
                  : '[browser-evaluate] onUnreadCountChanged listener: GAVE UP after 60 retries — wa-js never appeared, unread counts will not update'
              );
            }
          }, 500);
          return 'scheduled (wa-js not ready yet)';
        })
        .then((result: string) =>
          req.logger.info(`[${client.session}] onUnreadCountChanged listener: ${result}`)
        )
        .catch((e: any) =>
          req.logger.warn(
            `[onUnreadCountChanged] install failed: ${e?.message || e}`
          )
        );
    };

    // A page reload gets a fresh JS context (window.__winzappUnreadListenerInstalled
    // starts undefined again along with everything else wa-js re-injects), so
    // re-running installListener() here is exactly the reinstall the reload
    // needs — no separate reset step required.
    client.page.on('load', installListener);
    installListener();
  }

  /**
   * WinZapp patch: detect incoming WhatsApp calls by injecting a listener
   * directly into the WhatsApp Web page via page.evaluate, bypassing
   * wppconnect's own client.onIncomingCall() wrapper which stopped working
   * after a WhatsApp Web VoIP stack change (wa-js 4.5.0 bug, fixed in 4.6.0).
   *
   * Uses the same page.exposeFunction + page.evaluate pattern as
   * onUnreadCountChanged above. Two detection layers are installed:
   *
   *   1. WPP.on('call.incoming_call') — the wa-js event itself, in case the
   *      issue is only in wppconnect's wrapper and not in wa-js's internal
   *      registration.
   *   2. Direct Store access — if WPP exposes the internal CallStore/CallCollection,
   *      we hook its 'add' event directly, bypassing wa-js's event plumbing
   *      entirely.
   *
   * If both layers fire for the same call, the Python side receives two
   * events. This is harmless: the sound plays idempotently and the toast
   * deduplicates by nature (Windows suppresses identical toasts within a
   * short window).
   *
   * If neither layer works (WhatsApp changed too much), nothing breaks —
   * every call is wrapped in try/catch and failures are logged.
   */
  async onIncomingCallDirect(client: WhatsAppServer, req: Request) {
    try {
      await client.page.exposeFunction(
        '__winzappOnIncomingCall',
        (
          event: string,
          state: string,
          peerJid: string,
          callId: string,
          isVideo: boolean,
          isGroup: boolean,
          groupJid: string,
          callTimestamp: number,
          observedAt: number,
          waiting?: boolean
        ) => {
          req.io.to(`session:${client.session}`).emit('incomingcall', {
            session: client.session,
            data: {
              event: event,
              state: state,
              peerJid: peerJid,
              id: callId,
              isVideo: isVideo,
              isGroup: isGroup,
              groupJid: groupJid,
              timestamp: callTimestamp,
              observedAt: observedAt,
              // it came in during another call and waits (callWaiting.ts)
              ...(waiting ? { waiting: true } : {}),
            },
          });
        }
      );
    } catch (e) {
      // exposeFunction throws if a prior session already registered this
      // name on the same page (e.g. a reconnect reusing the browser) —
      // harmless, the existing binding still works.
    }

    try {
      await client.page.exposeFunction(
        '__winzappOnCallState',
        (
          event: string,
          state: string,
          peerJid: string,
          callId: string,
          isVideo: boolean,
          isGroup: boolean,
          groupJid: string,
          outgoing: boolean,
          callTimestamp: number,
          observedAt: number,
          endReason: string
        ) => {
          req.io.to(`session:${client.session}`).emit('callstate', {
            session: client.session,
            data: {
              event,
              state,
              peerJid,
              id: callId,
              isVideo,
              isGroup,
              groupJid,
              outgoing,
              timestamp: callTimestamp,
              observedAt,
              // why the call ended, when its state does not say (callEndReason.ts)
              ...(endReason ? { endReason } : {}),
            },
          });
        }
      );
    } catch (e) {
      // Same reconnect case as the incoming-call binding above.
    }

    try {
      // Media health of the call in progress, sampled by the page every few
      // seconds (see __winzappCallMediaPoll below). The engine's own
      // diagnostics are only kept for minutes inside the page, so every ~30 s
      // they are copied into this log, stripped of addresses and numbers.
      await client.page.exposeFunction(
        '__winzappOnCallMedia',
        (sample: any) => {
          if (!sample || typeof sample !== 'object') return;
          const scrub = (text: any): string =>
            String(text || '')
              .replace(/\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b/g, '<ip>')
              .replace(/[0-9a-f:]*:[0-9a-f:]*:[0-9a-f:]+/gi, '<ip>')
              .replace(/\S+@\S+/g, '<jid>')
              .replace(/\d{7,}/g, '<n>')
              .slice(0, 4000);
          if (sample.stats || sample.relays) {
            req.logger.info(
              `[${client.session}] [call-media] bytes_received=${Number(sample.bytesReceived) || 0} ` +
                `remotes=${JSON.stringify(sample.remotes || [])} ` +
                `stats=${scrub(sample.stats)} relays=${scrub(sample.relays)}`
            );
          }
          req.io.to(`session:${client.session}`).emit('callmedia', {
            session: client.session,
            data: {
              callId: String(sample.callId || ''),
              bytesReceived: Number(sample.bytesReceived) || 0,
              remotes: Array.isArray(sample.remotes) ? sample.remotes.slice(0, 64) : [],
            },
          });
        }
      );
    } catch (e) {
      // Same reconnect case as the bindings above.
    }

    const installListener = (attempt = 0) => {
      // CallStore is hydrated from persisted WhatsApp Web state at startup.
      // Its `add` event therefore does not necessarily mean "a call started
      // now". Refresh the boundary on every page load and reject older calls.
      const listenerStartedAt = Date.now();
      client.page
        .evaluate((listenerStartedAt: number) => {
          const WPP = (window as any).WPP;
          if (
            !WPP ||
            !WPP.on ||
            (window as any).__winzappIncomingCallInstalled
          ) {
            return (window as any).__winzappIncomingCallInstalled === true;
          }
          (window as any).__winzappIncomingCallInstalled = true;

          // WA-JS 4.5 only exposes the incoming offer publicly. Later states
          // live in CallStore, and some WhatsApp builds mutate them without
          // firing the expected Backbone event, so retain and poll by call id.
          const trackedCalls = new Map<string, any>();
          const ignoredHistoricalCallIds = new Set<string>();
          // Call-control actions run in separate page.evaluate() calls. Expose
          // one tiny bridge so a successful accept/reject/end can retire the
          // incoming-ring watchdog immediately instead of letting its 120 s
          // timeout fire against an already handled call.
          (window as any).__winzappForgetIncomingCall = (callId = '') => {
            const id = String(callId || '');
            if (id) trackedCalls.delete(id);
          };
          const CALL_START_GRACE_MS = 5000;
          let nativeCallCollection: any = null;
          try {
            const module = (window as any).require?.('WAWebCallCollection');
            // The current native call implementation emits change:activeCall
            // on the exported WAWebCallCollection object itself.  Prefer that
            // exact event source even when activeCall is still undefined; the
            // first transition is precisely the event we need to catch.
            nativeCallCollection =
              module && typeof module.on === 'function'
                ? module
                : module?.get?.() || module;
          } catch (e) {
            nativeCallCollection = null;
          }
          const stores = [
            nativeCallCollection,
            WPP?.whatsapp?.CallStore,
            WPP?.whatsapp?.CallCollection,
            (window as any).Store?.Call,
          ].filter((store, index, all) => store && all.indexOf(store) === index);
          const callIdOf = (call: any) =>
            String(
              call?.id?._serialized ||
              call?.id?.toString?.() ||
              call?.id ||
              ''
            );
          // The group of each incoming offer, read from the offer stanza
          // itself (installGroupCallFixes below): it arrives before WhatsApp
          // Web's CallModel carries groupJid.
          const offeredGroups = new Map<string, string>();
          const groupJidOf = (call: any) =>
            String(
              call?.groupJid?._serialized ||
              call?.groupJid?.toString?.() ||
              call?.get?.('groupJid')?._serialized ||
              call?.get?.('groupJid')?.toString?.() ||
              offeredGroups.get(callIdOf(call)) ||
              ''
            );
          const groupParticipantCountOf = (call: any): number => {
            const participants = call?.groupCallParticipants ?? call?.get?.('groupCallParticipants');
            if (Array.isArray(participants)) return participants.length;
            try {
              const models = participants?.getModelsArray?.();
              if (Array.isArray(models)) return models.length;
            } catch (_) {}
            if (typeof participants?.size === 'number') return participants.size;
            if (typeof participants?.length === 'number') return participants.length;
            return 0;
          };
          const isGroupCall = (call: any): boolean =>
            !!call?.isGroup || !!call?.isGroupCall ||
            !!call?.get?.('isGroup') || !!call?.peerJid?.isGroupCall?.() ||
            !!groupJidOf(call) || groupParticipantCountOf(call) > 1;
          const callStateOf = (call: any) => {
            const raw = String(
              call?.getState?.() || call?.state || call?.get?.('state') || ''
            );
            // WhatsApp Web 2.3000 may return its newer numeric VoIP enum even
            // though WA-JS 4.5 types still advertise strings. ReceivedCall (3)
            // and ReceivedCallWithoutOffer (8) both mean it is still ringing.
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
          const isIncomingRingingCall = (call: any) => {
            if (!call) return false;
            const state = callStateOf(call);
            const incomingRingStates = new Set([
              'INCOMING_RING',
              'PREACCEPT_RECEIVED',
              'ReceivedCall',
              'ReceivedCallWithoutOffer',
            ]);
            const isOutgoing =
              call?.outgoing === true ||
              call?.isOutgoing === true ||
              call?.direction === 'outgoing';
            return (
              !isOutgoing &&
              (incomingRingStates.has(state) ||
                call?.isIncoming === true ||
                call?.direction === 'incoming')
            );
          };
          const callTimestampOf = (call: any) => {
            const raw =
              call?.offerTime ??
              call?.timestamp ??
              call?.t ??
              call?.startTime ??
              call?.createdAt ??
              call?.get?.('offerTime') ??
              call?.get?.('timestamp') ??
              call?.get?.('t') ??
              0;
            const numeric = Number(raw);
            if (!Number.isFinite(numeric) || numeric <= 0) return 0;
            if (numeric >= 1e15) return Math.floor(numeric / 1000);
            if (numeric >= 1e12) return Math.floor(numeric);
            if (numeric >= 1e9) return Math.floor(numeric * 1000);
            return 0;
          };
          const isHistoricalIncomingCall = (call: any, source: string) => {
            const id = callIdOf(call);
            if (id && ignoredHistoricalCallIds.has(id)) return true;
            const timestamp = callTimestampOf(call);
            const receivedWhileOffline =
              call?.offerReceivedWhileOffline === true ||
              call?.get?.('offerReceivedWhileOffline') === true;
            const predatesListener =
              timestamp > 0 &&
              timestamp < listenerStartedAt - CALL_START_GRACE_MS;
            // A timestamp-less Store add is ambiguous because this collection
            // also hydrates persisted models. Fail closed; the public event
            // still covers a genuine live call when WA-JS provides it.
            const timestampLessStoreEvent = !timestamp && source === 'store';
            if (
              receivedWhileOffline ||
              predatesListener ||
              timestampLessStoreEvent
            ) {
              if (id) ignoredHistoricalCallIds.add(id);
              return true;
            }
            return false;
          };
          const peerJidOf = (call: any) =>
            String(
              call?.peerJid?._serialized ||
              call?.peerJid?.toString?.() ||
              call?.sender?._serialized ||
              call?.sender?.toString?.() ||
              call?.from?._serialized ||
              call?.from?.toString?.() ||
              ''
            );
          // An end is sent with what callEndReason.ts knows of it: WhatsApp
          // Web's state is the same for every end.
          const tellEnd = (
            call: any, state: string, send: (state: string, reason: string) => void
          ) => {
            const ends = (window as any).__winzappCallEnds;
            if (ends) ends.tell(callIdOf(call), state, send);
            else send(state, '');
          };
          const emitCallState = (event: string, call: any, state = '', evidence?: any) =>
            tellEnd(call, state, (told, reason) =>
              sendCallState(event, call, told, evidence, reason));
          const sendCallState = (
            event: string, call: any, state: string, evidence: any, endReason: string
          ) => {
            const callId = callIdOf(call);
            const peerJid = peerJidOf(call) || groupJidOf(call);
            // Group activeCall models can be published before peerJid/groupJid
            // is hydrated.  The call id is enough to keep the lifecycle alive;
            // later state/model updates enrich the peer metadata.
            if (!callId && !peerJid) return;
            (window as any).__winzappOnCallState(
              event,
              state,
              peerJid,
              callId,
              !!call?.isVideo || !!call?.isVideoCall,
              isGroupCall(call) || isGroupCall(evidence),
              groupJidOf(call) || groupJidOf(evidence),
              !!call?.outgoing,
              Math.floor(callTimestampOf(call) / 1000),
              Math.floor(Date.now() / 1000),
              endReason
            );
          };
          const emitCall = (event: string, call: any, state = '', evidence?: any) =>
            tellEnd(call, state, (told, reason) =>
              sendCall(event, call, told, evidence, reason));
          const sendCall = (
            event: string, call: any, state: string, evidence: any, endReason: string
          ) => {
            const callId = callIdOf(call);
            const peerJid = peerJidOf(call) || groupJidOf(call);
            if (!callId && !peerJid) return;
            (window as any).__winzappOnIncomingCall(
              event,
              state,
              peerJid,
              callId,
              !!call?.isVideo || !!call?.isVideoCall,
              isGroupCall(call) || isGroupCall(evidence),
              groupJidOf(call) || groupJidOf(evidence),
              Math.floor(callTimestampOf(call) / 1000),
              Math.floor(Date.now() / 1000)
            );
            sendCallState(event, call, state, evidence, endReason);
          };
          const rememberCall = (call: any) => {
            const id = callIdOf(call);
            if (!id || ignoredHistoricalCallIds.has(id)) return;
            const previous = trackedCalls.get(id) || {};
            trackedCalls.set(id, {
              call: call || previous.call,
              startedAt: previous.startedAt || Date.now(),
              missingSince: 0,
              foundInStore: previous.foundInStore || false,
            });
          };
          const findCall = (id: string) => {
            for (const store of stores) {
              try {
                // Newer WhatsApp Web builds keep an accepted native call only
                // in CallStore.activeCall instead of the legacy collection.
                // Without this lookup, the incoming-ring tracker kept polling
                // its stale INCOMING_RING snapshot and fired NOT_ANSWERED at
                // exactly 120 seconds even after WinZapp had accepted it.
                const active = store?.activeCall || store?.get?.('activeCall');
                if (active && callIdOf(active) === id) return active;
                const direct = store?.get?.(id);
                if (direct) return direct;
                const models =
                  store?.getModelsArray?.() || store?._models || store?.models || [];
                const found = models.find?.((model: any) => callIdOf(model) === id);
                if (found) return found;
              } catch (e) {
                // Try the next exported alias.
              }
            }
            return null;
          };

          // ── Group calls: never shown as the caller's private call ──
          // Two paths lost the group of an incoming group call. The ring:
          // emitIncomingOffer waits 1 s for CallModel.groupJid and then
          // announced the call without its group. The record: WhatsApp Web
          // writes the call log of a call that ended for us with
          // {isGroup: false} unless the reason is group_call_ended
          // (WAWebVoipActionWebHandleIncomingSignalingMessage, read over CDP
          // on 2026-10-28), so a group call that rang out landed in the
          // caller's private chat as a missed private call. The offer stanza
          // names the group (group-jid); it is kept by call id and handed to
          // both. Both modules can load after this script: retried.
          const rememberOfferedGroup = (stanza: any) => {
            const children = Array.isArray(stanza?.content) ? stanza.content : [];
            for (const child of children) {
              const attrs = child?.attrs || {};
              const id = String(attrs['call-id'] || '');
              const group = String(attrs['group-jid']?.toString?.() || attrs['group-jid'] || '');
              if (id && /@g\.us$/.test(group)) {
                offeredGroups.set(id, group);
                while (offeredGroups.size > 200) {
                  offeredGroups.delete(offeredGroups.keys().next().value as string);
                }
              }
            }
          };
          const installGroupCallFixes = (): boolean => {
            const requireWa = (name: string): any => {
              try {
                return (window as any).require?.(name);
              } catch (_) {
                return null;
              }
            };
            let done = true;
            const handler = requireWa('WAWebHandleVoipCall');
            if (typeof handler?.handleCall !== 'function') {
              done = false;
            } else if (!handler.handleCall.__winzappGroups) {
              const original = handler.handleCall;
              const wrapped = function (this: any, stanza: any, ...rest: any[]) {
                try {
                  rememberOfferedGroup(stanza);
                } catch (_) {
                  // Never let the group lookup break call handling.
                }
                return original.call(this, stanza, ...rest);
              };
              (wrapped as any).__winzappGroups = true;
              handler.handleCall = wrapped;
            }
            const notice = requireWa('WAWebVoipActionWriteCallLogOfferNotice');
            if (typeof notice?.generateCallLogOfferNotice !== 'function') {
              done = false;
            } else if (!notice.generateCallLogOfferNotice.__winzappGroups) {
              const original = notice.generateCallLogOfferNotice;
              const wrapped = function (this: any, details: any, ...rest: any[]) {
                let fixed = details;
                try {
                  const id = String(details?.callId || '');
                  if (details && !details.isGroup && id) {
                    const call = findCall(id);
                    const group = groupJidOf(call) || offeredGroups.get(id) || '';
                    if (group) {
                      const wid =
                        call?.groupJid ||
                        requireWa('WAWebWidFactory')?.createWid?.(group);
                      if (wid) fixed = { ...details, isGroup: true, groupJid: wid };
                    }
                  }
                } catch (_) {
                  fixed = details;
                }
                return original.call(this, fixed, ...rest);
              };
              (wrapped as any).__winzappGroups = true;
              notice.generateCallLogOfferNotice = wrapped;
            }
            return done;
          };
          if (!installGroupCallFixes()) {
            let tries = 0;
            const retry = window.setInterval(() => {
              tries += 1;
              if (installGroupCallFixes() || tries >= 120) window.clearInterval(retry);
            }, 5000);
          }
          const emitIncomingOffer = (
            call: any,
            attempt = 0,
            source = 'wpp'
          ) => {
            const id = callIdOf(call);
            const richCall = findCall(id) || call;
            if (isHistoricalIncomingCall(richCall, source)) return;
            const isGroup = isGroupCall(richCall) || isGroupCall(call);
            if (isGroup && !groupJidOf(richCall) && !groupJidOf(call) && attempt < 10) {
              window.setTimeout(() => {
                // A terminal Store event removes this id. Do not resurrect a
                // call that ended while we were waiting for group metadata.
                if (trackedCalls.has(id))
                  emitIncomingOffer(call, attempt + 1, source);
              }, 100);
              return;
            }
            emitCall('offer', richCall, 'INCOMING_RING', call);
          };

          // ── Layer 1: WPP.on('call.incoming_call') ──────────────────
          // Uses wa-js's own event, which MAY work if the bug is only
          // in wppconnect's Node-side wrapper rather than in wa-js's
          // internal event registration.
          try {
            WPP.on('call.incoming_call', (call: any) => {
              try {
                if (isHistoricalIncomingCall(call, 'wpp')) return;
                rememberCall(call);
                // The public WA-JS event can be a reduced object: it says the
                // call is a group call but omits groupJid. CallStore's model
                // contains the group id, so briefly wait for it before
                // announcing. The direct Store listener may win this race;
                // Python deduplicates both events by call id.
                emitIncomingOffer(call, 0, 'wpp');
              } catch (e) {
                // Never let one event kill the listener
              }
            });
          } catch (e) {
            // WPP.on might not support this event in this version
          }

          // ── Layer 2: direct internal CallStore access ──────────────
          // Current WhatsApp Web promotes native VoIP calls through
          // WAWebCallCollection.activeCall. Observe that property directly:
          // relying only on collection `add` or WA-JS's public event misses
          // real incoming calls on current builds.
          try {
            if (nativeCallCollection && typeof nativeCallCollection.on === 'function') {
              nativeCallCollection.on('change:activeCall', (call: any) => {
                try {
                  // Current WhatsApp Web passes the new active CallModel as the
                  // handler argument.  Do not require peerJid here: group calls
                  // can publish the model before peer/group metadata is hydrated.
                  const activeCall = call || nativeCallCollection.activeCall;
                  if (!activeCall) return;
                  const callId = callIdOf(activeCall);
                  const state = callStateOf(activeCall);
                  const definitelyOutgoing =
                    activeCall?.outgoing === true ||
                    activeCall?.isOutgoing === true ||
                    activeCall?.direction === 'outgoing' ||
                    ['CALLING', 'PRE_CALLING', 'CALL_B_STARTING'].includes(state);
                  const terminal = [
                    'ENDED', 'REJECTED', 'FAILED', 'NOT_ANSWERED',
                    'HANDLED_REMOTELY', 'REMOTE_CALL_IN_PROGRESS',
                  ].includes(state);

                  // An incoming activeCall may arrive one tick before its state
                  // and peer fields.  The id plus a non-outgoing active slot is
                  // sufficient to retain it and let emitIncomingOffer wait for
                  // group metadata rather than dropping the only notification.
                  const incomingCandidate =
                    !definitelyOutgoing &&
                    !terminal &&
                    !!callId &&
                    (isIncomingRingingCall(activeCall) || !state || isGroupCall(activeCall));
                  if (incomingCandidate) {
                    if (isHistoricalIncomingCall(activeCall, 'activeCallChange')) return;
                    rememberCall(activeCall);
                    emitIncomingOffer(activeCall, 0, 'activeCallChange');
                  } else if (state) {
                    emitCallState('state', activeCall, state);
                  }
                } catch (e) {
                  // A later activeCall transition or poll can recover.
                }
              });
            }

            for (const store of stores) {
              if (store && typeof store.on === 'function') {
                store.on('add', (call: any) => {
                  try {
                    // Only trigger for incoming calls (not outgoing)
                    const isIncoming =
                      call?.getState?.() === 'INCOMING_RING' ||
                      call?.isIncoming ||
                      call?.direction === 'incoming' ||
                      !call?.outgoing;
                    if (!isIncoming) return;

                    if (isHistoricalIncomingCall(call, 'store')) return;

                    const initialState = String(call?.getState?.() || 'INCOMING_RING');
                    emitCall('offer', call, initialState);
                    rememberCall(call);
                  } catch (e) {
                    // Never let one event kill the listener
                  }
                });
                const onStateChange = (call: any) => {
                  try {
                    const id = callIdOf(call);
                    if (ignoredHistoricalCallIds.has(id)) {
                      const ignoredState = callStateOf(call);
                      if (ignoredState && ignoredState !== 'INCOMING_RING') {
                        ignoredHistoricalCallIds.delete(id);
                      }
                      return;
                    }
                    const nextState = callStateOf(call);
                    if (!nextState) return;
                    emitCall('state', call, nextState);
                    if (nextState === 'INCOMING_RING') rememberCall(call);
                    else trackedCalls.delete(callIdOf(call));
                  } catch (e) {
                    // A malformed state update must not remove the listener.
                  }
                };
                // Collections re-emit model changes, including for a CallModel
                // that existed before our `add` listener saw it.
                store.on('change:state', onStateChange);
                store.on('change', onStateChange);
                store.on('remove', (call: any) => {
                  try {
                    const id = callIdOf(call);
                    if (ignoredHistoricalCallIds.delete(id)) return;
                    emitCall('ended', call, 'ENDED');
                    trackedCalls.delete(callIdOf(call));
                  } catch (e) {
                    // Never let one event kill the listener
                  }
                });
              }
            }
          } catch (e) {
            // Store access failed — not critical
          }

          // Poll only active incoming calls. If a model disappears for 2.5s,
          // WhatsApp has removed it after answer/rejection/caller cancellation.
          // Armed by armCallStatePoll() below, together with the activeCall
          // poll: both are created at the same moment and can lose their
          // timers the same way.
          const incomingCallPollTick = () => {
            (window as any).__winzappIncomingCallPollLastTick = Date.now();
            const now = Date.now();
            for (const [id, tracked] of trackedCalls.entries()) {
              try {
                const liveCall = findCall(id);
                const currentCall = liveCall || tracked.call;
                const state = callStateOf(currentCall);
                if (state && state !== 'INCOMING_RING') {
                  emitCall('state', currentCall, state);
                  trackedCalls.delete(id);
                  continue;
                }
                if (liveCall) {
                  tracked.call = liveCall;
                  tracked.missingSince = 0;
                  tracked.foundInStore = true;
                  continue;
                }

                if (tracked.foundInStore) {
                  tracked.missingSince = tracked.missingSince || now;
                }
                if (tracked.foundInStore && now - tracked.missingSince >= 2500) {
                  emitCall('ended', tracked.call, 'ENDED');
                  trackedCalls.delete(id);
                } else if (now - tracked.startedAt >= 120000) {
                  emitCall('timeout', tracked.call, 'NOT_ANSWERED');
                  trackedCalls.delete(id);
                }
              } catch (e) {
                // The next poll can recover from a transient Store mutation.
              }
            }
          };

          // Native WhatsApp Web VoIP keeps the active call on CallStore.activeCall
          // and may never add it to the legacy collection. Poll that slot so both
          // incoming and outgoing calls expose their complete lifecycle to Python.
          let lastActiveSignature = '';
          let lastActiveCall: any = null;
          let lastActiveIncomingOfferId = '';
          let activeCallMissingSince = 0;
          const ACTIVE_CALL_MISSING_GRACE_MS = 5000;
          // The grace above exists for one real case: WhatsApp briefly
          // replacing CallStore.activeCall mid-call. It cannot tell that apart
          // from a call that is simply over, so every rejected, unanswered or
          // remotely ended call waited the full 5 s before Python heard of it
          // -- measured live on 2026-09-21: a rejection left activeCall gone
          // (last state PREACCEPT_RECEIVED, absent from the collection) while
          // the call window stayed up until the user hung up by hand.
          //
          // The VoIP engine is the source of truth, and it answers the
          // question directly: getCallInfo() returns an empty string once no
          // call is ongoing (verified live), JSON naming the call otherwise.
          // So on each disappearance the engine is asked once; "no call" or
          // "ending" ends it now, and anything else keeps the grace (see
          // below for why "a different call_id" is not trusted).
          let engineEndProbe: 'idle' | 'pending' | 'ended' | 'ongoing' = 'idle';
          // Bumped on every return to 'idle'. A probe answers asynchronously;
          // one that resolves after its absence is over (activeCall came back,
          // or the grace already ended the call) must not leave its verdict
          // behind for the NEXT absence -- a stale 'ongoing' would skip that
          // probe and wait the full grace, a stale 'ended' would end the next
          // call on its first brief activeCall swap.
          let engineProbeGeneration = 0;
          const resetEngineEndProbe = () => {
            engineEndProbe = 'idle';
            engineProbeGeneration += 1;
          };
          const probeEngineForEnd = () => {
            const generation = engineProbeGeneration;
            const settle = (verdict: 'ended' | 'ongoing') => {
              if (generation === engineProbeGeneration) engineEndProbe = verdict;
            };
            engineEndProbe = 'pending';
            try {
              const getter =
                WPP?.whatsapp?.functions?.getVoipStackInterface ||
                WPP?.whatsapp?.getVoipStackInterface;
              if (typeof getter !== 'function') {
                settle('ongoing');
                return;
              }
              Promise.resolve(getter())
                .then((stack: any) => stack?.getCallInfo?.())
                .then((raw: any) => {
                  if (!raw) {
                    settle('ended');
                    return;
                  }
                  let info: any = raw;
                  if (typeof raw === 'string') {
                    try { info = JSON.parse(raw); } catch (_) { info = null; }
                  }
                  // Only "no call" and "ending" end it early. Whether the
                  // engine's call_id has the same form as the CallStore id has
                  // never been measured, so "the engine names another call" is
                  // not trusted: a mismatch of form alone would end every
                  // healthy call on its first brief activeCall swap.
                  settle(!info || info.call_ending === true ? 'ended' : 'ongoing');
                })
                .catch(() => settle('ongoing'));
            } catch (_) {
              settle('ongoing');
            }
          };
          const TERMINAL_CALL_STATES = new Set([
            'ENDED', 'REJECTED', 'FAILED', 'NOT_ANSWERED',
            'HANDLED_REMOTELY', 'REMOTE_CALL_IN_PROGRESS',
          ]);
          const callStatePollTick = () => {
            (window as any).__winzappCallStatePollLastTick = Date.now();
            try {
              (window as any).__winzappCallWaiting?.tick();
            } catch (_) { /* the call in progress is still followed */ }
            try {
              let activeCall: any = null;
              for (const store of stores) {
                activeCall = store?.activeCall || store?.get?.('activeCall') || activeCall;
                if (activeCall) break;
              }
              if (!activeCall) {
                activeCall =
                  WPP?.whatsapp?.CallStore?.activeCall ||
                  (window as any).Store?.Call?.activeCall ||
                  null;
              }

              // WhatsApp replaces CallStore.activeCall during some internal
              // state transitions/rejoins.  A single null poll used to become
              // a synthetic ENDED immediately, which could tear down a healthy
              // WinZapp call after it had been running for a while.  Recover
              // the same call from the collection first, then require a short
              // sustained absence before synthesizing an end event.
              if (!activeCall && lastActiveCall) {
                const previousId = callIdOf(lastActiveCall);
                if (previousId) activeCall = findCall(previousId);
              }

              if (!activeCall) {
                if (!lastActiveCall) {
                  activeCallMissingSince = 0;
                  return;
                }
                const previousState = callStateOf(lastActiveCall);
                if (TERMINAL_CALL_STATES.has(previousState)) {
                  emitCallState('state', lastActiveCall, previousState);
                  lastActiveCall = null;
                  lastActiveSignature = '';
                  activeCallMissingSince = 0;
                  return;
                }
                const now = Date.now();
                activeCallMissingSince = activeCallMissingSince || now;
                if (engineEndProbe === 'idle') probeEngineForEnd();
                if (
                  engineEndProbe !== 'ended' &&
                  now - activeCallMissingSince < ACTIVE_CALL_MISSING_GRACE_MS
                ) {
                  return;
                }
                emitCallState('ended', lastActiveCall, 'ENDED');
                lastActiveCall = null;
                lastActiveSignature = '';
                lastActiveIncomingOfferId = '';
                activeCallMissingSince = 0;
                resetEngineEndProbe();
                return;
              }

              activeCallMissingSince = 0;
              if (engineEndProbe !== 'idle') resetEngineEndProbe();
              // A call that waited (callWaiting.ts) can take the slot before the engine
              // said that the one before it is over: that end is told here, or the client
              // stays in it. Only for a call that rings here: a model replaced while
              // dialling or in a call is the case the grace above is for.
              const previousId = lastActiveCall ? callIdOf(lastActiveCall) : '';
              if (previousId && previousId !== callIdOf(activeCall) && isIncomingRingingCall(activeCall)
                  && callStateOf(lastActiveCall) !== 'INCOMING_RING'
                  && !TERMINAL_CALL_STATES.has(lastActiveSignature.split('|')[1])) {
                const previousState = callStateOf(lastActiveCall);
                emitCallState('ended', lastActiveCall,
                  TERMINAL_CALL_STATES.has(previousState) ? previousState : 'ENDED');
              }
              const state = callStateOf(activeCall);
              (window as any).__winzappCallEnds?.seen(callIdOf(activeCall), activeCall, state);
              // isVideo is part of the signature: a voice call upgraded to
              // video keeps its CallModel, its id and its ACTIVE state --
              // WhatsApp's handleVideoStateChange only flips isVideo on the
              // same model (read from the bundle, 2026-09-26). Without it the
              // upgrade never reached Python at all.
              const signature = [
                callIdOf(activeCall),
                state,
                peerJidOf(activeCall),
                activeCall?.outgoing ? '1' : '0',
                activeCall?.isVideo || activeCall?.isVideoCall ? 'v' : 'a',
              ].join('|');
              if (signature !== lastActiveSignature) {
                const activeId = callIdOf(activeCall);
                // Current WhatsApp Web can expose a ringing call only through
                // CallStore.activeCall.  The public call.incoming_call event is
                // not reliable enough to be the sole alert source (especially
                // for group calls). Promote that active slot into the exact same
                // incomingcall pipeline so Python rings, opens the accessible
                // dialog and can answer it. emitCall() also emits callstate.
                if (
                  isIncomingRingingCall(activeCall) &&
                  activeId &&
                  activeId !== lastActiveIncomingOfferId &&
                  !isHistoricalIncomingCall(activeCall, 'activeCall')
                ) {
                  rememberCall(activeCall);
                  emitCall('offer', activeCall, 'INCOMING_RING');
                  lastActiveIncomingOfferId = activeId;
                } else {
                  emitCallState('state', activeCall, state);
                }
                lastActiveSignature = signature;
              }
              lastActiveCall = activeCall;
            } catch (e) {
              // A later poll can recover from WhatsApp replacing CallStore.
            }
          };
          // This listener is installed as soon as WA-JS appears, which can be
          // before WhatsApp's own bundle has replaced window.setInterval and
          // clearInterval with its JSScheduler wrappers. Measured live on
          // 2026-09-21: the poll's native timer (id 4) had silently stopped
          // -- a logpoint on its first line never fired while a fresh
          // interval ticked normally -- so no call state reached Python at
          // all: an outgoing call the other person rejected kept the call
          // window open and the microphone capturing until the user hung up
          // by hand. The closure (lastActiveCall and friends) is kept; only
          // the timer is re-created, by the Node-side watchdog, whenever the
          // last tick is stale.
          // Both polls of this listener are (re)armed here. Clearing the old
          // ids is for a false-positive rearm (page busy > 2 s, old timers
          // alive); the first ids come from the browser's own setInterval, and
          // WhatsApp's clearInterval wrapper only cancels ids it issued
          // itself, so at worst an old timer keeps running once -- harmless,
          // the closures dedupe by signature.
          const armCallStatePoll = () => {
            for (const name of ['__winzappCallStatePoll', '__winzappIncomingCallPoll']) {
              try {
                window.clearInterval((window as any)[name]);
              } catch (_) {
                // An id from before WhatsApp's wrapper: nothing to clear.
              }
            }
            const now = Date.now();
            (window as any).__winzappCallStatePollLastTick = now;
            (window as any).__winzappIncomingCallPollLastTick = now;
            (window as any).__winzappCallStatePoll = window.setInterval(
              callStatePollTick,
              250
            );
            (window as any).__winzappIncomingCallPoll = window.setInterval(
              incomingCallPollTick,
              500
            );
          };
          (window as any).__winzappRearmCallStatePoll = armCallStatePoll;
          armCallStatePoll();
          // Media health: while the engine reports an ACTIVE call, report how
          // many bytes arrived and which remote participants it has connected
          // or timed out. The verdict ("connected but deaf") is Python's;
          // this only reads. Every ~30 s the engine's own statistics and relay
          // summary ride along so they reach wppconnect.log.
          try {
            window.clearInterval((window as any).__winzappCallMediaPoll);
          } catch (_) {
            // An id from before WhatsApp's wrapper: nothing to clear.
          }
          let mediaSampleBusy = false;
          let mediaSamples = 0;
          (window as any).__winzappCallMediaPoll = window.setInterval(() => {
            if (mediaSampleBusy) return;
            const getter =
              WPP?.whatsapp?.functions?.getVoipStackInterface ||
              WPP?.whatsapp?.getVoipStackInterface;
            if (typeof getter !== 'function') return;
            mediaSampleBusy = true;
            Promise.resolve(getter())
              .then(async (stack: any) => {
                const raw = await stack?.getCallInfo?.();
                if (!raw) return;
                let info: any = typeof raw === 'string' ? JSON.parse(raw) : raw;
                if (!info || info.call_state !== 6 || info.call_ending === true) return;
                const remotes = (Array.isArray(info.participants) ? info.participants : [])
                  .filter((p: any) => p && p.is_self !== true)
                  .map((p: any) => ({
                    connected: p.state === 1,
                    timedOut: p.rx_timedout === true,
                    packets: Number(p.rx_audio_packet_count) || 0,
                  }));
                let sample: any = {
                  callId: String(info.call_id || ''),
                  bytesReceived: Number(info.bytes_received) || 0,
                  remotes,
                };
                mediaSamples += 1;
                if (mediaSamples % 10 === 1) {
                  try { sample.stats = String(await stack.getShortStatisticString?.() || ''); } catch (_) { /* optional */ }
                  try {
                    const relays = await stack.getWebTransportRelayDebugSummary?.();
                    sample.relays = typeof relays === 'string' ? relays : JSON.stringify(relays || '');
                  } catch (_) { /* optional */ }
                }
                (window as any).__winzappOnCallMedia(sample);
              })
              .catch(() => undefined)
              .then(() => { mediaSampleBusy = false; });
          }, 3000);
          return true;
        }, listenerStartedAt)
        .then((installed: boolean) => {
          if (!installed && attempt < 120) {
            setTimeout(() => installListener(attempt + 1), 500);
          }
        })
        .catch((e: any) =>
          req.logger.warn(
            `[onIncomingCallDirect] install failed: ${e?.message || e}`
          )
        );
    };

    // Re-install on page reload (fresh JS context loses the listener)
    client.page.on('load', installListener);
    installListener();

    // The page-side call-state poll can lose its timer (see
    // armCallStatePoll above). Check its heartbeat from here and re-arm it;
    // one watchdog per client, replaced when listeners are wired again.
    const previousWatchdog = (client as any).__winzappCallPollWatchdog;
    if (previousWatchdog) clearInterval(previousWatchdog);
    let watchdogBusy = false;
    const watchdog = setInterval(() => {
      const page: any = client.page;
      if (!page || page.isClosed?.()) {
        clearInterval(watchdog);
        return;
      }
      if (watchdogBusy) return;
      watchdogBusy = true;
      page
        .evaluate(reviveStalledCallStatePoll, CALL_STATE_POLL_STALE_MS)
        .then((result: string) => {
          if (result === 'rearmed') {
            req.logger.warn(
              `[${client.session}] call-state poll had stopped ticking; re-armed`
            );
          }
        })
        .catch(() => undefined)
        .finally(() => {
          watchdogBusy = false;
        });
    }, CALL_STATE_POLL_WATCHDOG_MS);
    (client as any).__winzappCallPollWatchdog = watchdog;
  }

  /**
   * Idempotent connection finalization. Runs at most once whether triggered by
   * the onStateChange CONNECTED event or by a successful isConnected() retry, so
   * we never skip startHelper()/session-logged (GPT r1 #5) nor run them twice.
   */
  markConnected(client: WhatsAppServer, req: Request) {
    if ((client as any)._markedConnected) return;
    (client as any)._markedConnected = true;
    Object.assign(client, { status: 'CONNECTED', qrcode: null });
    req.logger.info(`Started Session: ${client.session}`);
    req.io.emit('session-logged', { status: true, session: client.session });
    try {
      startHelper(client, req);
    } catch (error) {
      req.logger.error(error);
    }
  }

  async checkStateSession(client: WhatsAppServer, req: Request) {
    await client.onStateChange((state) => {
      req.logger.info(`State Change ${state}: ${client.session}`);
      const conflits = [SocketState.CONFLICT];

      if (conflits.includes(state)) {
        client.useHere();
        return;
      }

      // The state event is the authority for status (GPT r1 #2). CONNECTED
      // promotes (idempotently); disconnect/unpaired states clear a stale
      // CONNECTED so the client stops believing it's online. CONFLICT is left
      // to useHere() above and is NOT treated as terminal.
      if (state === SocketState.CONNECTED) {
        this.markConnected(client, req);
      } else if (
        state === SocketState.UNPAIRED ||
        state === SocketState.UNPAIRED_IDLE ||
        state === SocketState.TIMEOUT ||
        state === SocketState.DEPRECATED_VERSION ||
        state === SocketState.PROXYBLOCK ||
        state === SocketState.TOS_BLOCK ||
        state === SocketState.SMB_TOS_BLOCK
      ) {
        // Allow a later CONNECTED to re-finalize (e.g. re-pair) by clearing the
        // once-guard, and drop the CONNECTED status so REST reports the truth.
        (client as any)._markedConnected = false;
        client.status = state;
      }
    });
  }

  async listenMessages(client: WhatsAppServer, req: Request) {
    const incomingCallListenerStartedAt = Date.now();

    await client.onMessage(async (message: any) => {
      eventEmitter.emit(`mensagem-${client.session}`, client, message);
      callWebHook(client, req, 'onmessage', message);
      if (message.type === 'location')
        client.onLiveLocation(message.sender.id, (location) => {
          callWebHook(client, req, 'location', location);
        });
    });

    await client.onAnyMessage(async (message: any) => {
      message.session = client.session;

      if (message.type === 'gp2' && message.subtype === 'subject') {
        const serialized = (value: any) =>
          value?._serialized || value?.id?._serialized || value || '';
        const candidates = [message.chatId, message.from, message.to].map(serialized);
        const groupId = candidates.find(
          (value: any) => typeof value === 'string' && value.endsWith('@g.us')
        );
        if (groupId) {
          let subject = message.body || message.subject || message.value || '';
          if (!subject) {
            try {
              const chat: any = await client.getChatById(groupId);
              subject =
                chat?.groupMetadata?.subject ||
                chat?.name ||
                chat?.formattedTitle ||
                '';
            } catch (e: any) {
              req.logger.warn(
                `[group-subject] Failed to resolve ${groupId}: ${e?.message || e}`
              );
            }
          }
          if (subject) {
            req.io.emit('groups.update', {
              data: [{ id: groupId, subject }],
              session: client.session,
            });
          }
        }
      }

      if (message.type === 'sticker') {
        download(message, client, req.logger);
      }

      // The Socket.IO event has its own download policy. callWebHook already
      // handles downloads for configured webhook destinations; its default
      // autoDownload=true must not inline every received file into this event
      // when no webhook exists (nor download twice when one does exist).
      if (req.serverOptions?.websocket?.autoDownload) {
        await autoDownload(client, req, message);
      }

      req.io.emit('received-message', {
        response: message,
        session: client.session,
      });
      if (req.serverOptions.webhook.onSelfMessage && message.fromMe)
        callWebHook(client, req, 'onselfmessage', message);
    });

    // WhatsApp re-delivers an edited message under its ORIGINAL key.id, but
    // that re-delivery only ever arrives through this dedicated
    // chat.msg_edited/onMessageEdit event — never through onAnyMessage
    // above, whose chat.new_message hook simply never fires for an edit.
    // Without this, an edit made by anyone else than the WinZapp user was
    // silently dropped server-side: nothing at all reached the Python
    // client until the next full resync re-fetched the chat from scratch
    // and picked up the current text that way. Re-emitting through the
    // SAME 'received-message' event onAnyMessage already uses is
    // deliberate: WAPI.processMessageObj() serializes an edit's `msg`
    // identically to a normal message (same key.id as the original), so
    // it flows straight into the existing same-id dedup check in
    // MainWindow.on_new_message() (client/main.py's _apply_possible_edit())
    // that was already built for exactly this — it just never received a
    // live edit event to actually detect until now.
    await client.onMessageEdit(async (eventOrChat: any, _id?: string, legacyMessage?: any) => {
      // Current WPPConnect emits one { chat, id, msg } object even though its
      // public type still declares the legacy three-argument callback.
      //
      // The last fallback is a SHAPE check, not a bare `?? eventOrChat`. The
      // guard below exists precisely for the case where a wrapper arrives
      // with no `msg`, and accepting the wrapper itself defeats it: `{chat,
      // id}` is truthy and an object, so it would sail through and be
      // re-emitted on 'received-message' as if it were a serialized message.
      // Python then feeds it to on_new_message()'s same-id dedup and into
      // _apply_possible_edit(), which compares the stored text against a
      // body that does not exist — a much worse failure than a dropped edit,
      // and a silent one. A real serialized message always carries `type`
      // (or at least `body`); a `{chat, id}` wrapper carries neither.
      const looksSerialized =
        eventOrChat &&
        typeof eventOrChat === 'object' &&
        (eventOrChat.type !== undefined || eventOrChat.body !== undefined);
      const message =
        legacyMessage ?? eventOrChat?.msg ?? (looksSerialized ? eventOrChat : undefined);
      if (!message || typeof message !== 'object') {
        req.logger.warn(
          `[${client.session}] onMessageEdit emitted without a serialized message`
        );
        return;
      }
      message.session = client.session;
      req.io.emit('received-message', {
        response: message,
        session: client.session,
      });
      callWebHook(client, req, 'onmessageedit', message);
    });

    await client.onIncomingCall(async (call) => {
      const rawOfferTime = Number((call as any)?.offerTime || 0);
      const offerTimeMs =
        rawOfferTime >= 1e15
          ? Math.floor(rawOfferTime / 1000)
          : rawOfferTime >= 1e12
          ? Math.floor(rawOfferTime)
          : rawOfferTime >= 1e9
          ? Math.floor(rawOfferTime * 1000)
          : 0;
      const receivedWhileOffline =
        (call as any)?.offerReceivedWhileOffline === true;
      const predatesListener =
        offerTimeMs > 0 && offerTimeMs < incomingCallListenerStartedAt - 5000;

      if (receivedWhileOffline || predatesListener) {
        req.logger.info(
          '[incomingcall] ignored historical offer from WhatsApp state hydration'
        );
        return;
      }

      req.io.to(`session:${client.session}`).emit('incomingcall', {
        ...call,
        session: client.session,
        timestamp: offerTimeMs ? Math.floor(offerTimeMs / 1000) : 0,
        observedAt: Math.floor(Date.now() / 1000),
      });
      callWebHook(client, req, 'incomingcall', call);
    });
  }

  async listenAcks(client: WhatsAppServer, req: Request) {
    await client.onAck(async (ack) => {
      req.io.emit('onack', { ...ack, session: client.session });
      callWebHook(client, req, 'onack', ack);
    });
  }

  async onPresenceChanged(client: WhatsAppServer, req: Request) {
    const page = client.page;
    await client.onPresenceChanged(async (presenceChangedEvent) => {
      if (!legacyPresenceOwnerCurrent(client, req, page)) return;
      if (forwardLegacyContactPresence(client, presenceChangedEvent)) {
        req.io.emit('onpresencechanged', {
          ...presenceChangedEvent,
          session: client.session,
        });
      }
      // Preserve the existing webhook payload and source. The new native
      // snapshot bridge is local Socket.IO only and never calls a webhook.
      callWebHook(client, req, 'onpresencechanged', presenceChangedEvent);
    });
  }

  /** Owned local group activity; legacy group webhook shape stays unchanged. */
  async onGroupPresenceBridge(client: WhatsAppServer, req: Request) {
    installGroupPresenceBridge(client, req);
  }

  async onReactionMessage(client: WhatsAppServer, req: Request) {
    await client.onReactionMessage(async (reaction: any) => {
      req.io.emit('onreactionmessage', {
        ...reaction,
        session: client.session,
      });
      callWebHook(client, req, 'onreactionmessage', reaction);
    });
  }

  async onRevokedMessage(client: WhatsAppServer, req: Request) {
    await client.onRevokedMessage(async (response: any) => {
      req.io.emit('onrevokedmessage', {
        ...response,
        session: client.session,
      });
      callWebHook(client, req, 'onrevokedmessage', response);
    });
  }
  async onPollResponse(client: WhatsAppServer, req: Request) {
    await client.onPollResponse(async (response: any) => {
      req.io.emit('onpollresponse', {
        ...response,
        session: client.session,
      });
      callWebHook(client, req, 'onpollresponse', response);
    });
  }
  async onLabelUpdated(client: WhatsAppServer, req: Request) {
    await client.onUpdateLabel(async (response: any) => {
      req.io.emit('onupdatelabel', {
        ...response,
        session: client.session,
      });
      callWebHook(client, req, 'onupdatelabel', response);
    });
  }

  encodeFunction(data: any, webhook: any) {
    data.webhook = webhook;
    return JSON.stringify(data);
  }

  decodeFunction(text: any, client: any) {
    const object = JSON.parse(text);
    if (object.webhook && !client.webhook) client.webhook = object.webhook;
    delete object.webhook;
    return object;
  }

  getClient(session: any) {
    let client = clientsArray[session];

    if (!client)
      client = clientsArray[session] = {
        status: null,
        session: session,
      } as any;
    return client;
  }
}
