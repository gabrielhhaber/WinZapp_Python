// Self-contained: Puppeteer serializes the exported function on its own into the
// WhatsApp page, so nothing here may reach a helper outside it.

export type MetaAiTermsInput = {
  accept: boolean;
  fallbackId: string;
  timeoutMs: number;
  rereadMs: number;
};

export type MetaAiTermsResult = {
  noticeId: string;
  state: 'ACCEPTED' | 'NOT_ACCEPTED' | 'UNKNOWN';
  error?: string;
};

// Meta AI refuses every message until the account accepted its terms notice.
// The notice is a privacy disclosure (PDFN), not a legacy ToS notice:
// TosManager.setState/maybeUpdateServer marks it locally and never records it
// with WhatsApp. These are the stanzas WhatsApp Web's own terms dialog sends,
// the same ones the Neonize bridge uses (neonize_bridge/remaining.py):
//   <iq xmlns="tos" type="get"><request><notice id="20250502"/></request></iq>
//   <iq xmlns="tos" type="set"><trackable id="20250502" result="105"/></iq>
// (105: the dialog was shown; 5: accepted.)
export async function metaAiTermsInPage({
  accept,
  fallbackId,
  timeoutMs,
  rereadMs,
}: MetaAiTermsInput): Promise<MetaAiTermsResult> {
  const WPP = (window as any).WPP;
  let gating: any;
  try {
    gating = WPP?.loader?.moduleRequire?.('WAWebBotGating');
  } catch {
    gating = null;
  }
  const noticeId = String(gating?.getMasterBotNoticeId?.() ?? fallbackId);

  const send = async (type: 'get' | 'set', child: any): Promise<any> => {
    const socket = WPP.whatsapp.websocket;
    const stanza = socket.wap(
      'iq',
      { to: 's.whatsapp.net', type, xmlns: 'tos', id: socket.generateId() },
      [child]
    );
    let timer: any;
    try {
      const answer: any = await Promise.race([
        socket.sendSmaxStanza(stanza),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('timeout')), timeoutMs);
        }),
      ]);
      if (!answer || answer.attrs?.type === 'error') throw new Error('refused');
      return answer;
    } finally {
      clearTimeout(timer);
    }
  };

  const children = (node: any, tag: string): any[] =>
    Array.isArray(node?.content) ? node.content.filter((c: any) => c?.tag === tag) : [];

  // As WhatsApp Web reads it: a notice it names is accepted unless state="false".
  const read = async (): Promise<MetaAiTermsResult['state']> => {
    try {
      const wap = WPP.whatsapp.websocket.wap;
      const answer = await send(
        'get',
        wap('request', null, [wap('notice', { id: noticeId })])
      );
      const notice = children(children(answer, 'tos')[0], 'notice').find(
        (n: any) => String(n.attrs?.id) === noticeId
      );
      if (!notice) return 'UNKNOWN';
      return String(notice.attrs.state) === 'false' ? 'NOT_ACCEPTED' : 'ACCEPTED';
    } catch {
      return 'UNKNOWN';
    }
  };

  const before = await read();
  if (before === 'ACCEPTED') return { noticeId, state: before };
  if (!accept) {
    if (before !== 'UNKNOWN') return { noticeId, state: before };
    // WhatsApp could not be asked: what WhatsApp Web remembers locally.
    try {
      const local = WPP.loader.moduleRequire('WAWebTos').TosManager.getState(noticeId);
      if (local === 'ACCEPTED' || local === 'NOT_ACCEPTED') {
        return { noticeId, state: local };
      }
    } catch {
      // No local state either: unknown, and the client sends anyway.
    }
    return { noticeId, state: 'UNKNOWN' };
  }

  const record = (result: string) =>
    send('set', WPP.whatsapp.websocket.wap('trackable', { id: noticeId, result }));
  try {
    await record('105');
  } catch {
    // Only the "shown" mark; the acceptance below is what counts.
  }
  try {
    await record('5');
  } catch {
    return { noticeId, state: 'UNKNOWN', error: 'accept-refused' };
  }
  let state = await read();
  if (state !== 'ACCEPTED') {
    // WhatsApp may take a moment to show what it has just taken.
    await new Promise((resolve) => setTimeout(resolve, rereadMs));
    state = await read();
  }
  return { noticeId, state };
}
