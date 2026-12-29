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
  // Why a query or a stanza failed, for the log: there is no other way to
  // tell a transport that does not work from a refusal. No personal data.
  failures?: string[];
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

  const failures: string[] = [];
  const note = (step: string, error: any) =>
    failures.push(`${step}: ${String(error?.message || error).slice(0, 120)}`);
  const done = (
    state: MetaAiTermsResult['state'],
    error?: string
  ): MetaAiTermsResult => ({
    noticeId,
    state,
    ...(error ? { error } : {}),
    ...(failures.length ? { failures } : {}),
  });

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
      if (!answer) throw new Error('empty answer');
      if (answer.attrs?.type === 'error') {
        const code = children(answer, 'error')[0]?.attrs?.code;
        throw new Error(`refused ${code ?? ''}`.trim());
      }
      return answer;
    } finally {
      clearTimeout(timer);
    }
  };

  const children = (node: any, tag: string): any[] =>
    Array.isArray(node?.content)
      ? node.content.filter((c: any) => c?.tag === tag)
      : [];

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
      if (!notice) {
        note('read', 'notice not named in the answer');
        return 'UNKNOWN';
      }
      return String(notice.attrs.state) === 'false'
        ? 'NOT_ACCEPTED'
        : 'ACCEPTED';
    } catch (error) {
      note('read', error);
      return 'UNKNOWN';
    }
  };

  const before = await read();
  if (before === 'ACCEPTED') return done(before);
  if (!accept) {
    if (before !== 'UNKNOWN') return done(before);
    // WhatsApp could not be asked: what WhatsApp Web remembers locally.
    try {
      const local = WPP.loader
        .moduleRequire('WAWebTos')
        .TosManager.getState(noticeId);
      if (local === 'ACCEPTED' || local === 'NOT_ACCEPTED') {
        return done(local);
      }
    } catch {
      // No local state either: unknown, and the client sends anyway.
    }
    return done('UNKNOWN');
  }

  const record = (result: string) =>
    send(
      'set',
      WPP.whatsapp.websocket.wap('trackable', { id: noticeId, result })
    );
  try {
    await record('105');
  } catch (error) {
    // Only the "shown" mark; the acceptance below is what counts.
    note('shown', error);
  }
  try {
    await record('5');
  } catch (error) {
    note('accept', error);
    return done('UNKNOWN', 'accept-refused');
  }
  let state = await read();
  if (state !== 'ACCEPTED') {
    // WhatsApp may take a moment to show what it has just taken.
    await new Promise((resolve) => setTimeout(resolve, rereadMs));
    state = await read();
  }
  return done(state);
}
