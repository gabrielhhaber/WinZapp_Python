"""SummaryVisualMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

The pictures and videos of an AI summary carry their description, not a bare
"[Image]" / "[Video]" marker. Before the transcript is built (after the voice
step, summary_voice.py):

* a picture or video that already has a saved description uses it as it is, and
  so does one described earlier in this session (a plain dictionary on the
  panel: nothing is written to the message, so its row does not change);
* the newest ones that have none (``MAX_VISUAL_DESCRIPTIONS``) are described one
  after another with the providers the person set up for that kind, behind the
  same progress window as the voice step (Cancel drops the whole summary);
* each kind (pictures, videos) asks the AI window's consent first, remembered
  the same way; saying no, a message that fails or the limit leaves a marker and
  the result window says how many were not described;
* a video is described from frames only: its sound never leaves the computer.

The vault hiding the chat stops the run without a word about its messages.
Nothing here logs the text, the contact, a message id or a provider's answer.
"""
import copy
import logging

from app_paths import global_dir
from core.ai_credentials import CredentialError, CredentialStore
from core.ai_media import config as ai_config
from core.ai_media import usage as ai_usage
from core.ai_media.errors import DescriptionError
from core.ai_media.payload import prepare_media
from core.ai_media.prompts import first_question, instructions
from core.ai_media.saved import saved_description
from core.ai_media.service import Operation, run_chain
from core.ai_media.summary_visual import kinds_of, visual_kind, visual_to_describe
from core.ai_media.summary_voice_choice import STOPPING_CATEGORIES
from core.ai_media.transcript import spoken_answer
from ui.conversation_panel.media_paths import cached_media_path
from ui.conversation_panel.summary_voice import (
    _LOCKED, _VoiceRun, mw_language, voice_progress_tick,
)

#: Descriptions kept for the session, so a second summary of the same stretch
#: does not ask again. Never kept for a locked chat.
_CACHE_LIMIT = 200

#: A short paragraph per picture: a summary needs what is in it, not a report.
_PROFILE = "fast"


class SummaryVisualMixin:
    """Describe a summary's pictures and videos, for ConversationsPanel."""

    def _summary_visual_cache(self):
        return self.__dict__.setdefault("_summary_visual_texts", {})

    def _summary_visual_known(self, jid, msg) -> str:
        """The description to use for ``msg`` without a request, or ""."""
        kind = visual_kind(msg)
        if not kind:
            return ""
        msg_id = (msg.get("key") or {}).get("id", "")
        return (saved_description(msg, kind) or self._summary_visual_cache().get((jid, msg_id), ""))

    def _summary_visual_texts_for(self, jid, messages, voice) -> dict:
        """message id -> description made for this summary or kept from an earlier
        one, for the pictures and videos of ``messages`` (a saved description is
        read from the message itself)."""
        cache = self._summary_visual_cache()
        made = getattr(voice, "visuals", None) or {}
        found = {}
        for msg in messages:
            if not visual_kind(msg):
                continue
            msg_id = (msg.get("key") or {}).get("id", "")
            text = made.get(msg_id) or cache.get((jid, msg_id))
            if text:
                found[msg_id] = text
        return found

    def _summary_visual_plan(self, messages, jid, config):
        """(the messages to describe, how many more are over the limit, their
        kinds) for ``config``: only those a provider is set up for."""
        saved = CredentialStore(global_dir()).saved()
        to_run, over = visual_to_describe(
            messages,
            lambda msg: bool(self._summary_visual_known(jid, msg)),
            lambda msg: ai_config.offered_kind(msg, config, saved) == visual_kind(msg))
        return to_run, over, kinds_of(to_run)

    def _summary_visual_consent(self, app, config, jid, kinds) -> set:
        """The kinds the person agreed to send, asking once per kind (the AI
        window's own question, remembered for a common chat, asked every time
        for a locked one). Saying no never cancels the summary."""
        from ui.dialogs.ai_result_dialog import ask_consent

        mw = self.main_window
        saved = CredentialStore(global_dir()).saved()
        locked = mw.is_chat_locked(jid)

        def track(dialog):
            self._summary_consent_dialog = dialog
            self._summary_consent_jid = jid

        granted = set()
        for kind in kinds:
            providers = ai_config.chain(config, kind, lambda p: p in saved)
            if providers and ask_consent(
                    self, mw.i18n, app, config, providers, kind, locked,
                    valid=lambda: not getattr(mw, "_shutting_down", False)
                    and not mw.is_chat_hidden_by_vault(jid),
                    track=track):
                granted.add(kind)
        return granted

    def _summary_visual_step(self, jid, voice, plan, granted, follows_open_chat, on_done):
        """Describe the planned pictures and videos, then call ``on_done(voice)``
        on the wx thread (at once when nothing is to run; never when the person
        cancels). ``voice`` (the voice step's outcome) carries the results."""
        mw = self.main_window
        to_run, over, _kinds = plan
        chosen = [msg for msg in to_run if visual_kind(msg) in granted]
        voice.visual_failed = len(to_run) - len(chosen)  # declined kinds stay markers
        voice.visual_over_limit = over
        if not chosen:
            # Nothing is described, so "only the newest N were" would be untrue: every
            # picture and video left over the limit is simply one that was not described.
            voice.visual_failed += over
            voice.visual_over_limit = 0
        if (getattr(mw, "_shutting_down", False) or mw.is_chat_hidden_by_vault(jid)
                or (follows_open_chat and (self.conversation or {}).get("remoteJid") != jid)):
            return
        if not chosen:
            on_done(voice)
            return
        app, config = self._ai_settings()
        saved = CredentialStore(global_dir()).saved()
        run = _VoiceRun(jid, chosen, voice, on_done, follows_open_chat)
        run.worker = self._summary_visual_worker
        run.status = mw.i18n.t("ai_summary_visual_progress").format(index=1, total=len(chosen))
        run.language = mw_language(mw)
        run.chains = {kind: ai_config.chain(config, kind, lambda p: p in saved) for kind in granted}
        run.models = {kind: ai_config.models_for(config, kind) for kind in granted}
        run.endpoints = ai_config.endpoints(config)
        run.frames = config.get("video_frames", "several")
        run.cache_ok = not mw.is_chat_locked(jid)
        self._summary_voice_run = run
        try:
            stop_sentence = self._run_summary_voice(run)
        finally:
            run.running = False
        self._finish_summary_voice(run, stop_sentence)

    # ── The worker (the progress window's job thread) ─────────────────────────

    def _summary_visual_worker(self, run, announce):
        """Describe the run's messages one after another, announcing each start;
        the sentence it stopped with, or None."""
        mw = self.main_window
        i18n = mw.i18n
        store = CredentialStore(global_dir())
        stop_sentence = None
        try:
            for msg in run.order:
                if run.cancelled.is_set():
                    break
                if mw.is_chat_hidden_by_vault(run.jid):
                    stop_sentence = _LOCKED
                    break
                run.index += 1
                progress = (i18n.t("ai_summary_visual_progress").format(index=run.index, total=run.total)
                            if run.index > 1 else None)
                announce(progress, voice_progress_tick(run.index, run.total))
                kind = visual_kind(msg)
                providers = run.chains.get(kind) or []
                operation = Operation(kind, local=ai_config.has_local(providers))
                with run.lock:
                    run.current = operation
                if run.cancelled.is_set():
                    operation.cancel()
                try:
                    text = self._summary_visual_one(msg, kind, providers, run, store, operation)
                except (DescriptionError, CredentialError) as exc:
                    category = getattr(exc, "category", "credentials")
                    if category == "cancelled":
                        run.cancelled.set()
                        break
                    run.outcome.visual_failed += 1
                    logging.info("[ai-media] a summary picture or video failed: %s", category)
                    if category in STOPPING_CATEGORIES:
                        stop_sentence = i18n.t(f"ai_error_{category}")
                        break
                    continue
                finally:
                    with run.lock:
                        run.current = None
                msg_id = (msg.get("key") or {}).get("id", "")
                if not text:
                    run.outcome.visual_failed += 1
                    continue
                run.outcome.visuals[msg_id] = text
                if run.cache_ok:
                    cache = self._summary_visual_cache()
                    if len(cache) >= _CACHE_LIMIT:
                        cache.pop(next(iter(cache)))
                    cache[(run.jid, msg_id)] = text
        except Exception as exc:
            logging.error("[ai-media] the summary picture step stopped: %s", type(exc).__name__)
            run.outcome.visual_failed += 1
            stop_sentence = i18n.t("ai_error_response")
        return stop_sentence

    def _summary_visual_one(self, msg, kind, providers, run, store, operation) -> str:
        """The description of one picture or video ("" when the answer is empty)."""
        mw = self.main_window
        snapshot = copy.deepcopy(msg)
        msg_id = (snapshot.get("key") or {}).get("id", "")
        msg_type = snapshot.get("messageType", "")
        info = (snapshot.get("message") or {}).get(msg_type) or {}
        loader = self._ai_loader(snapshot, kind, cached_media_path(msg_type, msg_id), mw.key)
        operation.check()
        prepared = prepare_media(kind, loader(operation), str(info.get("mimetype") or ""),
                                 _PROFILE, run.frames)
        operation.check()
        answer, _provider = run_chain(
            operation, providers, run.models[kind], store.get, prepared, (), first_question(kind),
            instructions(run.language, _PROFILE, kind, run.frames), _PROFILE,
            usage_sink=ai_usage.persist, endpoints=run.endpoints)
        return spoken_answer(answer or "")
