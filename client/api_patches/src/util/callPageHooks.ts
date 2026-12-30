// Installs what WinZapp adds to WhatsApp Web's own call modules.
import { installCallEndReasonsInPage } from './callEndReason';
import { installCallWaitingInPage } from './callWaiting';

// page -> the install under way; a later one (a reload) replaces it
const rounds = new WeakMap<object, number>();

/** Installs it now and on every page load. The modules come with WhatsApp Web's
 * VoIP code, some time after the login, so it goes on trying. */
export function installCallPageHooks(client: any, logger: any) {
  const page = client?.page;
  if (!page) return;
  const known = rounds.has(page);           // wired again by a reconnection
  const start = () => {
    const mine = (rounds.get(page) || 0) + 1;
    rounds.set(page, mine);
    const install = async (hook: () => boolean, name: string, attempt = 0): Promise<void> => {
      if (rounds.get(page) !== mine || page.isClosed?.()) return;
      try {
        if (await page.evaluate(hook)) logger?.info?.(`[${client.session}] ${name} installed`);
        else setTimeout(() => install(hook, name, attempt + 1), attempt < 60 ? 1000 : 15000);
      } catch (e: any) {
        // A navigation destroys the context; the load that follows starts over.
        logger?.warn?.(`[${name}] install failed: ${e?.message || e}`);
      }
    };
    install(installCallEndReasonsInPage, 'call end reasons');
    install(installCallWaitingInPage, 'call waiting');
  };
  if (!known) page.on('load', start);
  start();
}
