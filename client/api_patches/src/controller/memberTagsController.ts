import type { Request, Response } from 'express';

// Member tags: the short text each member of a group writes about themselves
// ("Teacher", "Building 3"), which WhatsApp shows beside their name. Reads
// everyone's and changes one's own; nobody changes another person's.
//
// WhatsApp Web's own modules, read over CDP on 2026-12-26 (2.3000.1060814934):
// WAWebMemberLabelJob keeps the tags (group -> member's @lid -> {label,
// lastEditTimestamp}), WAWebMemberLabelCommonUtils says which texts it accepts
// and WAWebSendMemberLabelAction sends the change, an empty text removing the
// tag. The sender is loaded only with the window that edits it, so it is asked
// for by that window's name; loading it opens nothing.
// The Neonize bridge answers the same bodies (neonize_bridge/member_tags.py).
const validGroup = (value: unknown): value is string =>
  typeof value === 'string' && /^\d+(-\d+)?@g\.us$/.test(value);

// The two run inside the page: self-contained, no closure over anything here.
export async function memberTagsInPage(request: { groupId: string }): Promise<any> {
  const page = globalThis as any;
  const functions = page.WPP?.whatsapp?.functions;
  const factory = page.WPP?.whatsapp?.WidFactory;
  let job: any;
  try {
    job = page.require('WAWebMemberLabelJob');
  } catch (_) {
    return { error: 'unavailable' };
  }
  // Where it is now, then where older builds had it: the old module stays
  // without the function (docs/traps/whatsapp-web-version-pin.md).
  const users = ['WAWebUserUtils', 'WAWebUserPrefsMeUser']
    .map((name) => { try { return page.require(name); } catch (_) { return null; } })
    .find((found) => typeof found?.getMeLidUserOrThrow === 'function');
  if (!factory || typeof job?.getMemberLabelsForGroups !== 'function') return { error: 'unavailable' };
  const labels: Map<any, any> = (await job.getMemberLabelsForGroups({ chatId: request.groupId })) ?? new Map();
  let me = '', myPhone = '';
  try { me = users.getMeLidUserOrThrow().toString(); } catch (_) { /* no @lid of ours known */ }
  try { myPhone = users.getMaybeMePnUser()?.toString() ?? ''; } catch (_) { /* nor the number */ }
  const tags: any[] = [];
  let mine = '';
  for (const [member, value] of Array.from(labels.entries())) {
    const id = String(member);
    const tag = typeof value?.label === 'string' ? value.label.trim() : '';
    if (!tag) continue;
    let phone = '';
    try { phone = functions?.getPhoneNumber?.(factory.createWid(id))?.toString() ?? ''; } catch (_) { /* unknown */ }
    if (id === me || (phone && phone === myPhone)) mine = tag;
    tags.push({ id, phone, tag });
  }
  return { mine, tags };
}

export async function setMemberTagInPage(
  request: { groupId: string; tag: string; loadTimeout: number; sendTimeout: number }
): Promise<any> {
  const page = globalThis as any;
  const W = page.WPP?.whatsapp;
  const module = (name: string) => {
    try { return page.require(name); } catch (_) { return null; }
  };
  const within = async (work: Promise<any>, limit: number) => {
    let timer: any;
    const late = new Promise((resolve) => { timer = setTimeout(() => resolve('late'), limit); });
    try { return await Promise.race([work, late]); } finally { clearTimeout(timer); }
  };
  const rules = module('WAWebMemberLabelCommonUtils');
  if (!W?.WidFactory || !W?.ChatStore || typeof rules?.isMemberLabelStrValid !== 'function') {
    return { error: 'unavailable' };
  }
  if (!rules.isMemberLabelStrValid(request.tag)) return { error: 'invalid_tag' };
  const wid = W.WidFactory.createWid(request.groupId);
  const chat = W.ChatStore.get(wid);
  if (!chat) return { error: 'group_unavailable' };
  if (W.GroupMetadataStore?.get?.(wid)?.participants?.iAmMember?.() === false) return { error: 'not_in_group' };
  let sender = module('WAWebSendMemberLabelAction');
  if (!sender) {
    const loader = module('Bootloader');
    if (typeof loader?.loadModules !== 'function') return { error: 'unavailable' };
    await within(new Promise((resolve) => {
      loader.loadModules(['WAWebMemberLabelCreateUpdateModal.react'], resolve, 'winzapp');
    }), request.loadTimeout);
    sender = module('WAWebSendMemberLabelAction');
  }
  if (typeof sender?.sendMemberLabelMsg !== 'function') return { error: 'unavailable' };
  const result = await within(sender.sendMemberLabelMsg(chat, request.tag), request.sendTimeout);
  // Late is not refused: the page goes on trying to send it.
  if (result === 'late') return { error: 'unconfirmed' };
  return result?.messageSendResult === 'OK' ? { done: true } : { error: 'refused' };
}

const STATUS: Record<string, number> = {
  invalid_tag: 400, not_in_group: 403, group_unavailable: 404, refused: 409, unavailable: 503, unconfirmed: 504,
};

async function answer(req: Request, res: Response, run: (page: any, groupId: string) => Promise<any>) {
  const groupId = req.params.groupId;
  if (!validGroup(groupId)) return res.status(400).json({ status: 'error', code: 'invalid_group' });
  try {
    const result = await run((req.client as any)?.page, groupId);
    if (result?.error) {
      return res.status(STATUS[result.error] ?? 500).json({ status: 'error', code: result.error });
    }
    return res.status(200).json({ status: 'success', response: result });
  } catch (_) {
    // The error's text can hold the group's id (docs/traps/log-pii.md).
    req.logger?.error?.('member-tags failed');
    return res.status(500).json({ status: 'error', code: 'member_tags_failed' });
  }
}

export async function memberTags(req: Request, res: Response) {
  return answer(req, res, (page, groupId) => page.evaluate(memberTagsInPage, { groupId }));
}

export async function setMemberTag(req: Request, res: Response) {
  const tag = req.body?.tag;
  if (typeof tag !== 'string') return res.status(400).json({ status: 'error', code: 'invalid_tag' });
  return answer(req, res, (page, groupId) => page.evaluate(setMemberTagInPage, {
    groupId, tag: tag.trim(), loadTimeout: 10000, sendTimeout: 20000 }));
}
