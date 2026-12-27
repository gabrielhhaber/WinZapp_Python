// WinZapp patch: where a media's file is downloaded from.
//
// `clientUrl`, `url` and `deprecatedMms3Url` come from the message, so they were
// written by who sent it. Asking them as they are would let a contact make this
// computer call any address (and learn its IP) just by sending a photo. The file
// is always on WhatsApp's own servers, so nothing else is ever asked.

const CDN = 'https://mmg.whatsapp.net';

/** `address` when it is on one of WhatsApp's servers, else ''. */
function ofWhatsapp(address: unknown): string {
  try {
    const url = new URL(String(address || '').trim());
    // the parsed host: "https://mmg.whatsapp.net@other.example" is other.example
    const ours = url.protocol === 'https:' && url.hostname.endsWith('.whatsapp.net')
      && !url.port && !url.username && !url.password;
    return ours ? url.href : '';
  } catch (_) {
    return '';
  }
}

/** The path of `address` (a whole one, or a directPath) on WhatsApp's own host. */
export function onWhatsappHost(address: unknown): string {
  try {
    const text = String(address || '').trim();
    const { pathname, search } = new URL(text, CDN);
    // no slash: "data:", "javascript:"; the text would become part of the host
    return text && pathname.startsWith('/') ? `${CDN}${pathname}${search}` : '';
  } catch (_) {
    return '';
  }
}

/**
 * The address of a message's file, always on WhatsApp's servers; '' without one.
 * After a re-upload WhatsApp Web renews `directPath` and leaves the dead link in
 * `deprecatedMms3Url`, so the path is asked first.
 */
export function mediaAddress(media: any): string {
  const { clientUrl, url, deprecatedMms3Url, directPath } = media || {};
  return ofWhatsapp(clientUrl) || ofWhatsapp(url) || onWhatsappHost(directPath)
    || ofWhatsapp(deprecatedMms3Url)
    || [clientUrl, url, deprecatedMms3Url].map(onWhatsappHost).find(Boolean) || '';
}

/** `media` with that address in `clientUrl`, the first field decryptFile() reads. */
export function withMediaAddress(media: any): any {
  const address = mediaAddress(media);
  if (address) media.clientUrl = address;
  return media;
}
