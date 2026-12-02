"""VoiceTranslationMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Translates foreign voice messages while strictly respecting WinZapp's existing
AI and translation architecture (`ai_actions.py`, `bulk_transcription.py`, and
`translation_actions.py`):

* Manual `Translate message` (Applications menu / Shift+Enter) on a voice note
  uses any saved transcription, or transcribes it through the user's configured
  online AI audio provider chain (with standard AI consent) when enabled and
  available, or local Whisper otherwise; then translates via the configured
  translation engine and ALWAYS presents it in the read-only dialog, also when
  the speech is already in the target language (the dialog says so and shows
  the text). `Translate in the message row` (``inline=True``) is the other menu
  item: it puts the translation in the row, following the configured
  `DISPLAY_APPEND` / `DISPLAY_REPLACE` (a separate-window setting falls back to
  appending), as the text-message translation does.
* Automatic translation translates recent incoming foreign voice notes (the
  same age filter as text) right after automatic local Whisper or online AI
  transcription completes.

Methods run with ``self`` bound to the ConversationsPanel instance.
"""

from __future__ import annotations

import copy
from dataclasses import replace
import logging
from types import SimpleNamespace

import wx

from app_paths import global_dir
from core.ai_credentials import CredentialError, CredentialStore, store_for_translation
from core.ai_media import config as ai_config, usage as ai_usage
from core.ai_media.errors import DescriptionError
from core.ai_media.payload import prepare_media
from core.ai_media.prompts import first_question, instructions
from core.ai_media.service import Operation, RequestToken, run_chain, submit
from core.ai_media.transcript import spoken_answer
from core.message_translation import (
    DISPLAY_APPEND,
    DISPLAY_SEPARATE,
    NO_AGE_LIMIT_MINUTES,
    counts_against_limit,
    credential_id,
    message_identity,
    not_ready_key,
    reserve_automatic_request,
    sends_text_out,
    translation_model_ready,
    uses_key,
)
from core.translation_fallback import translate_chain
from core.transcription import errors, stored as stored_transcription
from core.voice_translation import (
    automatic_voice_candidate,
    is_foreign_language,
    is_translatable_voice,
    saved_voice_transcription,
)
from ui.conversation_panel.media_paths import cached_media_path
from ui.conversation_panel.summary_voice import VoiceOutcome, _VoiceRun
from ui.dialogs.ai_result_dialog import ask_consent
from ui.dialogs.translation_settings import provider_label


class VoiceTranslationMixin:
    def _voice_translation_selection(self):
        return stored_transcription.selection_from_settings(
            getattr(self.main_window, "settings", None)
        )

    def _voice_translation_text(self, message) -> str:
        """Text backing a voice message translation cache lookup."""
        text, _lang = saved_voice_transcription(message, self._voice_translation_selection())
        return text

    def _confirm_locked_voice_translation(self, jid: str, provider: str) -> bool:
        mw = self.main_window
        t = mw.i18n.t
        answer = wx.MessageBox(
            t("translation_locked_confirm").format(provider=provider),
            t("translation_message"),
            wx.YES_NO | wx.NO_DEFAULT,
            self,
        )
        return (
            answer == wx.YES
            and not self._translation_chat_hidden(jid)
            and (self.conversation or {}).get("remoteJid") == jid
        )

    def _present_voice_translation(self, jid, key, config, text, answer, message, inline) -> None:
        """Show a manual voice translation: in the read-only dialog by default (so
        the media row stays as it is), in the row when the person asked for it.
        The dialog path leaves the shared translation cache and the row display
        mode alone: it is a reading aid, not a change of how rows look."""
        if inline:
            if config.display == DISPLAY_SEPARATE:
                config = replace(config, display=DISPLAY_APPEND)
            self._present_translation(jid, key, config, text, answer, message=message, manual=True)
            return
        if (self.conversation or {}).get("remoteJid") != jid or self._translation_chat_hidden(jid):
            return
        self._show_translation(
            self._translation_for_reading(message, answer),
            original=text,
            same=answer.strip() == text.strip(),
            jid=jid,
        )

    def _on_translate_voice_message(self, message, inline: bool = False) -> None:
        """Translate a voice message via configured AI / local Whisper + configured translator."""
        mw = self.main_window
        t = mw.i18n.t
        config = self._translation_settings()
        if not config.provider:
            mw.output(t("translation_not_configured"))
            return
        if not translation_model_ready(config):
            mw.output(t(not_ready_key(config)))
            return
        jid = (self.conversation or {}).get("remoteJid", "")
        if not jid or self._translation_chat_hidden(jid):
            return
        key = message_identity(message)
        if not key:
            return
        if getattr(self, "_manual_translation", None) is not None:
            mw.output(t("ai_error_busy"))
            return

        selection = self._voice_translation_selection()
        saved_text, saved_lang = saved_voice_transcription(message, selection)
        provider = provider_label(t, config.provider)

        if saved_text:
            if mw.is_chat_locked(jid) and sends_text_out(config.provider):
                if not self._confirm_locked_voice_translation(jid, provider):
                    return
            self._translate_voice_text(jid, key, message, config, saved_text, saved_lang, provider, inline)
            return

        app, ai_settings = self._ai_settings()
        saved_keys = CredentialStore(global_dir()).saved()
        offered = ai_config.offered_kind(message, ai_settings, saved_keys)
        if offered == "audio":
            providers = ai_config.chain(ai_settings, "audio", lambda p: p in saved_keys)
            locked = mw.is_chat_locked(jid)
            if not ask_consent(
                self,
                mw.i18n,
                app,
                ai_settings,
                providers,
                "audio",
                locked,
                valid=lambda: (
                    not self._translation_chat_hidden(jid)
                    and (self.conversation or {}).get("remoteJid") == jid
                ),
            ):
                return
            if (locked and sends_text_out(config.provider)
                    and config.provider not in providers):
                if not self._confirm_locked_voice_translation(jid, provider):
                    return
            self._transcribe_online_then_translate_voice(
                jid, key, message, config, provider, ai_settings, providers, inline
            )
            return

        if mw.is_chat_locked(jid) and sends_text_out(config.provider):
            if not self._confirm_locked_voice_translation(jid, provider):
                return
        if self._transcription_in_progress() or self._summary_voice_running():
            mw.output(t("ai_error_busy"))
            return

        mw.output(t("voice_translate_transcribing"))
        self._transcribe_local_then_translate_voice(jid, key, message, config, provider, inline)

    def _translate_voice_text(self, jid, key, message, config, text, detected_lang, provider,
                              inline: bool = False) -> None:
        mw = self.main_window
        t = mw.i18n.t
        cached = getattr(self, "_translation_results", {}).get(key)
        if cached and cached[1] == text and replace(cached[0], display=config.display) == config:
            self._present_voice_translation(jid, key, config, text, cached[2], message, inline)
            return
        if not is_foreign_language(detected_lang, config.language):
            self._present_voice_translation(jid, key, config, text, text, message, inline)
            return

        token = self._manual_translation = RequestToken()
        offered = []

        def complete(answer, error):
            self._manual_translation = None
            if (getattr(mw, "_shutting_down", False)
                    or (self.conversation or {}).get("remoteJid") != jid
                    or self._translation_chat_hidden(jid)
                    or self._translation_settings() != config):
                return
            current = stored_transcription.find_record(getattr(self, "_sorted_messages", None), key[1]) or message
            if error:
                if self._offer_translation_fallback(config, error, text, token, complete, jid, offered):
                    return
                mw.output(t(error))
            else:
                self._present_voice_translation(jid, key, config, text, answer, current, inline)

        try:
            self._submit_translation(config, text, token, complete)
        except DescriptionError as error:
            complete(None, error.key)
        else:
            mw.output(t("translation_sending").format(provider=provider))

    def _transcribe_online_then_translate_voice(
        self, jid, key, message, config, provider, ai_settings, providers, inline: bool = False
    ) -> None:
        mw = self.main_window
        t = mw.i18n.t
        snapshot = copy.deepcopy(message)
        msg_id = (snapshot.get("key") or {}).get("id", "")
        info = (snapshot.get("message") or {}).get("audioMessage") or {}
        loader = self._ai_loader(snapshot, "audio", cached_media_path("audioMessage", msg_id), mw.key)
        operation = Operation("audio", local=ai_config.has_local(providers))
        self._manual_translation = operation
        ui_language = getattr(mw.i18n, "language", "") or ""
        profile = ai_settings["profile"]
        models = ai_config.models_for(ai_settings, "audio")
        endpoints = ai_config.endpoints(ai_settings)

        def work():
            operation.check()
            prepared = prepare_media("audio", loader(operation), str(info.get("mimetype") or ""), profile)
            operation.check()
            store = CredentialStore(global_dir())
            answer, used_provider = run_chain(
                operation,
                providers,
                models,
                store.get,
                prepared,
                (),
                first_question("audio"),
                instructions(ui_language, profile, "audio"),
                profile,
                usage_sink=ai_usage.persist,
                endpoints=endpoints,
            )
            return spoken_answer(answer or ""), used_provider

        def complete(outcome, error):
            self._manual_translation = None
            if (getattr(mw, "_shutting_down", False)
                    or (self.conversation or {}).get("remoteJid") != jid
                    or self._translation_chat_hidden(jid)
                    or self._translation_settings() != config):
                return
            if error:
                mw.output(t(error))
                return
            text, used_provider = outcome if isinstance(outcome, tuple) else ("", "")
            text = (text or "").strip()
            if not text:
                mw.output(t("transcription_note_no_speech"))
                return
            current = stored_transcription.find_record(getattr(self, "_sorted_messages", None), key[1]) or message
            stored_result = SimpleNamespace(
                text=text,
                language=None,
                language_probability=None,
                model_id=used_provider,
                backend=stored_transcription.ONLINE_BACKEND,
                vad_used=True,
            )
            self._store_bulk_transcription(jid, current, stored_result, False, None)
            self._translate_voice_text(jid, key, current, config, text, "", provider, inline)

        try:
            submit(work, lambda outcome, error: wx.CallAfter(complete, outcome, error))
        except DescriptionError as error:
            complete(None, error.key)
        else:
            mw.output(t("voice_translate_transcribing"))

    def _transcribe_local_then_translate_voice(self, jid, key, message, config, provider,
                                               inline: bool = False) -> None:
        mw = self.main_window
        t = mw.i18n.t
        outcome = {"status": "failed", "result": None, "reason": ""}

        def worker(run, _announce):
            try:
                if mw.is_chat_hidden_by_vault(run.jid):
                    outcome["status"] = "cancelled"
                    return None
                result, error = self._bulk_transcribe_one(run, message)
            except Exception as exc:
                logging.error("[voice translation] local transcription failed: %s", type(exc).__name__)
                return None
            if run.cancelled.is_set():
                outcome["status"] = "cancelled"
                return None
            if error is not None or result is None or result.is_empty:
                code = error.code if error is not None else errors.BACKEND_ERROR
                outcome["reason"] = t(errors.error_i18n_key(code)).format(**errors.error_i18n_values(code))
                return None
            outcome["status"] = "ok"
            outcome["result"] = result
            wx.CallAfter(self._store_bulk_transcription, run.jid, message, result, False, None)
            return None

        run = _VoiceRun(jid, [message], VoiceOutcome(), None, True)
        run.worker = worker
        run.parent = self
        run.status = t("voice_translate_transcribing")
        run.title = t("translation_message")
        self._summary_voice_run = run
        try:
            self._run_summary_voice(run)
        finally:
            run.running = False

        if outcome["status"] == "cancelled" or self._translation_chat_hidden(jid):
            return
        if outcome["status"] != "ok" or outcome["result"] is None:
            mw.output(outcome["reason"] or t(errors.error_i18n_key(errors.BACKEND_ERROR)))
            return
        result = outcome["result"]
        if (self.conversation or {}).get("remoteJid") != jid or self._translation_settings() != config:
            return
        self._translate_voice_text(
            jid, key, message, config, result.text.strip(), getattr(result, "language", ""), provider,
            inline,
        )

    def _voice_translation_candidate(self, message, config) -> bool:
        if automatic_voice_candidate(message, config):
            return True
        return (message_identity(message) in getattr(self, "_translation_backlog_keys", ())
                and automatic_voice_candidate(
                    message, replace(config, max_age_minutes=NO_AGE_LIMIT_MINUTES)))

    def _maybe_auto_translate_voice(self, jid: str, message: dict, result) -> None:
        """Automatically translate a newly transcribed foreign voice message."""
        mw = self.main_window
        if getattr(mw, "_shutting_down", False) or self._automatic_translation_paused():
            return
        if not is_translatable_voice(message) or (message.get("key") or {}).get("fromMe"):
            return
        text = (getattr(result, "text", "") or "").strip()
        key = message_identity(message)
        if not text or not key:
            return
        config = self._translation_settings()
        if (not translation_model_ready(config)
                or not config.automatic
                or not self._voice_translation_candidate(message, config)
                or not self._automatic_translation_enabled(jid, config)
                or not is_foreign_language(getattr(result, "language", ""), config.language)):
            return

        cached = getattr(self, "_translation_results", {}).get(key)
        if cached and cached[:2] == (config, text):
            return

        token = RequestToken()

        def complete(answer, error):
            if error:
                self._automatic_translation_failed(error, config)
            elif config == self._translation_settings() and self._automatic_translation_enabled(jid, config):
                self._present_translation(jid, key, config, text, answer, message=message, manual=False)

        def submit_voice_auto():
            api_key = ""
            if uses_key(config.provider):
                try:
                    cid = credential_id(config)
                    api_key = store_for_translation(CredentialStore(global_dir()), cid).get(cid)
                except CredentialError:
                    raise DescriptionError("credentials") from None
            if counts_against_limit(config, api_key):
                reserve_automatic_request(self._translation_app(), config)
            return translate_chain(config, api_key, text, token, self._translation_alternates(config))

        submit(submit_voice_auto, lambda answer, error: wx.CallAfter(complete, answer, error))
