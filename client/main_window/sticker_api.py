"""The engine's /stickers/ routes: favourite and recent stickers, sending a
sticker already on WhatsApp's servers, (un)favouriting one.

Both engines answer the same routes (client/api_patches/src/controller/
stickersController.ts on WPPConnect, neonize_bridge/stickers.py on Neonize).
Every method blocks on HTTP: call it from a worker thread. A refusal raises
StickerError with the route's code (core/sticker_picker.ERROR_KEYS says what
WinZapp tells the person). A sent sticker reaches the conversation through
the socket's echo of the message, as a forward does.
"""

import requests

from core.api_client import api_get, api_post
from core.message_edit import connection_refused
from core.quote_fallback import quote_fallback
from core.send_contract import send_failure_is_ambiguous
from core.sticker_picker import UNCONFIRMED, answer_list


#: seconds: above what the engine may take to find the file; a send that
#: takes longer still is told as not confirmed, never as not sent
SEND_TIMEOUT = 90


class StickerError(Exception):
    def __init__(self, code="", status=0):
        super().__init__(code or "sticker_error")
        self.code = code or ""
        self.status = status


class StickerApiMixin:
    def _stickers_url(self, path: str) -> str:
        return f"{self.wpp_server}:{self.wpp_port}/api/{self.token}/stickers/{path}"

    def _stickers_call(self, path: str, payload=None, timeout: int = 20) -> dict:
        headers = {"Authorization": f"Bearer {self.token}"}
        if payload is None:
            response = api_get(self._stickers_url(path), headers=headers, timeout=timeout)
        else:
            response = api_post(self._stickers_url(path), json=payload,
                                headers=headers, timeout=timeout)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        if response.status_code >= 400 or body.get("status") != "success":
            raise StickerError(str(body.get("code") or ""), response.status_code)
        return body

    def _sticker_source(self, chat_jid: str, msg_key: dict) -> dict:
        """The `messageId` of a sticker message, serialized as the routes want."""
        chat = (chat_jid or "").replace("@s.whatsapp.net", "@c.us")
        return {"messageId": self._serialize_msg_id(chat, msg_key or {})}

    def list_favorite_stickers(self) -> list:
        return answer_list(self._stickers_call("favorites"))

    def list_recent_stickers(self) -> list:
        return answer_list(self._stickers_call("recent"))

    def send_sticker(self, target_jid: str, sticker: dict = None, source_jid: str = "",
                     msg_key: dict = None, quoted: dict = None) -> dict:
        """Send `sticker` (a descriptor) or the sticker of message `msg_key`
        in `source_jid` to `target_jid`, quoting `quoted` when given. A failure
        that may have come after the sticker left has the code UNCONFIRMED."""
        phone = self._resolve_jid_for_send(target_jid)
        # WPPConnect's statusConnection looks a recipient up as a phone number
        # unless it is told it is a group or a channel (an @lid it knows).
        payload = {"phone": phone, "isGroup": phone.endswith("@g.us"),
                   "isNewsletter": phone.endswith("@newsletter")}
        if msg_key:
            payload.update(self._sticker_source(source_jid, msg_key))
        else:
            payload["sticker"] = sticker
        quoted_key = (quoted or {}).get("key") if isinstance(quoted, dict) else None
        if quoted_key and quoted_key.get("id"):
            payload["quotedMessageId"] = self._serialize_quoted_id(quoted, fallback_jid=phone)
            # Neonize may not hold the quoted message (core/quote_fallback.py)
            described = quote_fallback(quoted)
            if described:
                payload["quotedMessage"] = described
        try:
            return self._post_sticker(payload)
        except StickerError as error:
            # as every other send: an @lid chat WhatsApp Web has not loaded
            # yet is refused before anything is sent (_resolve_jid_for_send)
            legacy = (self._legacy_phone_for_send(phone)
                      if error.code == "sticker_chat_not_found" and phone.endswith("@lid") else "")
            if not legacy:
                raise
        payload["phone"] = legacy
        return self._post_sticker(payload)

    def _post_sticker(self, payload: dict) -> dict:
        # The engine may ask the phone for an expired file first (up to 55 s on
        # Neonize, media_retry.BUDGET, and 58 s on WPPConnect, LAST_START_MS in
        # stickersController.ts): giving up before it does would say
        # "not sent" of a sticker that then goes out.
        try:
            answer = self._stickers_call("send", payload, timeout=SEND_TIMEOUT)
        except StickerError as error:
            if not error.code and send_failure_is_ambiguous(error.status):
                raise StickerError(UNCONFIRMED, error.status) from error
            raise
        except requests.RequestException as error:
            if connection_refused(error):
                raise
            raise StickerError(UNCONFIRMED) from error
        return answer.get("response") or {}

    def set_sticker_favorite(self, favorite: bool, sticker: dict = None,
                             source_jid: str = "", msg_key: dict = None) -> None:
        payload = {"favorite": bool(favorite)}
        if msg_key:
            payload.update(self._sticker_source(source_jid, msg_key))
        else:
            payload["sticker"] = sticker
        self._stickers_call("favorite", payload)

    def sticker_is_favorite(self, source_jid: str, msg_key: dict) -> bool:
        body = self._stickers_call("favorite-state", self._sticker_source(source_jid, msg_key))
        return bool((body.get("response") or {}).get("favorite"))

    def forget_recent_sticker(self, filehash: str) -> bool:
        body = self._stickers_call("recent/remove", {"id": filehash})
        return bool((body.get("response") or {}).get("removed"))
