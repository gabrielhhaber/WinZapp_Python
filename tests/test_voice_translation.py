"""Offline unit tests for foreign voice message translation (provider-agnostic)."""

import ast
from pathlib import Path
from types import SimpleNamespace

from core import voice_translation
from core.message_translation import (
    TranslationSettings, cached_translation, message_identity, translated_body,
)
from core.transcription import stored as stored_transcription
from ui.conversation_panel import voice_translation as ui_voice_translation
from ui.conversation_panel.voice_translation import VoiceTranslationMixin

ROOT = Path(__file__).resolve().parents[1]


class _FakeI18n:
    language = "pt-BR"

    @staticmethod
    def t(key):
        if "sending" in key:
            return f"[{key}] {{provider}}"
        if "result" in key:
            return f"[{key}] {{text}}"
        return key


class _FakePanel(VoiceTranslationMixin):
    def __init__(self, *, translation_cfg, ai_settings=None, saved_keys=()):
        self.outputs = []
        self.presented = []
        self.shown = []
        self.submitted = []
        self.stored = []
        self.conversation = {"remoteJid": "551199999@s.whatsapp.net"}
        self._sorted_messages = []
        self._translation_results = {}
        self._manual_translation = None
        self._summary_voice_run = None
        self._cfg = translation_cfg
        self._ai_cfg = ai_settings or {
            "enabled": False,
            "order": ["openai", "groq", "mistral"],
            "routes": {},
            "disabled": [],
            "models": {"openai": "gpt-4.1-mini", "groq": "qwen/qwen3.8-27b", "mistral": "ministral-3b-latest"},
            "local_urls": {},
            "transcribe_models": {"openai": "gpt-4o-mini-transcribe", "groq": "whisper-large-v3-turbo", "mistral": "voxtral-mini-transcribe-3"},
            "kinds": {"audio": True},
            "profile": "balanced",
            "consented": [],
        }
        self._saved_keys = set(saved_keys)
        self._auto_enabled = True
        self._bulk_result = None
        self._bulk_error = None
        self.main_window = SimpleNamespace(
            i18n=_FakeI18n(),
            settings=SimpleNamespace(get=lambda *a, **kw: None),
            key=b"k" * 32,
            output=lambda text, **_kw: self.outputs.append(text),
            is_chat_locked=lambda _jid: False,
            is_chat_hidden_by_vault=lambda _jid: False,
        )

    def _translation_app(self):
        return SimpleNamespace(
            get=lambda *_a, **_kw: None,
            update=lambda _key, fn: fn({
                "provider": self._cfg.provider,
                "model": self._cfg.model,
                "language": self._cfg.language,
                "automatic": self._cfg.automatic,
                "daily_limit": self._cfg.daily_limit,
                "display": self._cfg.display,
            }),
        )

    def _translation_settings(self):
        return self._cfg

    def _translation_chat_hidden(self, _jid):
        return False

    def _automatic_translation_paused(self):
        return False

    def _automatic_translation_enabled(self, _jid, _config):
        return self._auto_enabled

    def _ai_settings(self):
        return SimpleNamespace(), self._ai_cfg

    def _ai_loader(self, _snapshot, _kind, _path, _key):
        return lambda _token: b"OggS\x00fake-audio-bytes"

    def _transcription_in_progress(self):
        return False

    def _summary_voice_running(self):
        return False

    def _translation_alternates(self, _config):
        return []

    def _submit_translation(self, config, text, _token, complete):
        self.submitted.append((config, text))
        complete(f"TR({text})", None)

    def _present_translation(self, jid, key, config, original, answer, *, message, manual=False):
        self.presented.append((jid, key, config, original, answer, manual))

    def _translation_for_reading(self, _message, answer):
        return answer

    def _show_translation(self, answer, *, original, same, jid):
        self.shown.append((answer, original, same, jid))

    def _automatic_translation_failed(self, error, config):
        self.outputs.append(("auto_failed", error, config.provider))

    def _store_bulk_transcription(self, jid, msg, result, inline, item):
        self.stored.append((jid, msg, result, inline, item))

    def _bulk_transcribe_one(self, _run, _msg):
        return self._bulk_result, self._bulk_error

    def _run_summary_voice(self, run):
        run.worker(run, lambda *_a, **_kw: None)


def _voice_msg(msg_id="m1", *, from_me=False, saved_text="", saved_lang="", backend="whisper"):
    msg = {
        "key": {"remoteJid": "551199999@s.whatsapp.net", "id": msg_id, "fromMe": from_me},
        "messageType": "audioMessage",
        "message": {"audioMessage": {"mimetype": "audio/ogg; codecs=opus"}},
    }
    if saved_text:
        msg[stored_transcription.TRANSCRIPTION_KEY] = {
            "at": 100.0,
            "text": saved_text,
            "language": saved_lang,
            "model_id": "base",
            "backend": backend,
        }
    return msg


def test_is_translatable_voice_filters_audio_and_skips_text_videos_deleted():
    assert voice_translation.is_translatable_voice({"messageType": "audioMessage"}) is True
    assert voice_translation.is_translatable_voice({
        "messageType": "documentMessage",
        "message": {"documentMessage": {"mimetype": "audio/mpeg"}},
    }) is True
    assert voice_translation.is_translatable_voice({
        "messageType": "documentMessage",
        "message": {"documentMessage": {"mimetype": "video/mp4"}},
    }) is False
    assert voice_translation.is_translatable_voice({"messageType": "videoMessage"}) is False
    assert voice_translation.is_translatable_voice({"messageType": "conversation", "message": {"conversation": "hi"}}) is False
    assert voice_translation.is_translatable_voice({"messageType": "audioMessage", "isDeleted": True}) is False


def test_saved_voice_transcription_handles_local_and_online_records():
    local_msg = _voice_msg(saved_text="Hello there", saved_lang="en", backend="whisper")
    assert voice_translation.saved_voice_transcription(local_msg) == ("Hello there", "en")

    online_msg = _voice_msg(saved_text="Bonjour", saved_lang="", backend=stored_transcription.ONLINE_BACKEND)
    assert voice_translation.saved_voice_transcription(online_msg) == ("Bonjour", "")


def test_is_foreign_language_compares_base_codes_cleanly():
    assert voice_translation.is_foreign_language("en", "pt-BR") is True
    assert voice_translation.is_foreign_language("pt", "pt-BR") is False
    assert voice_translation.is_foreign_language("pt-PT", "pt-BR") is False
    assert voice_translation.is_foreign_language("es", "Portuguese") is True
    assert voice_translation.is_foreign_language("pt", "Portuguese") is False
    assert voice_translation.is_foreign_language("", "pt-BR") is True


def test_cached_and_translated_body_support_explicit_voice_text():
    msg = {"key": {"remoteJid": "551199999@s.whatsapp.net", "id": "m1"}, "messageType": "audioMessage"}
    cfg = SimpleNamespace(display="append")
    results = {("551199999@s.whatsapp.net", "m1"): (cfg, "Hello world", "Olá mundo")}
    assert cached_translation(results, msg, text="Hello world") == "Olá mundo"
    rendered = translated_body(
        "Mensagem de voz, duração: 0:03",
        results,
        msg,
        lambda _k: "Trad: {text}",
        text="Hello world",
    )
    assert "Olá mundo" in rendered


def test_manual_translate_uses_saved_transcription_with_configured_translator():
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR", display="separate")
    panel = _FakePanel(translation_cfg=cfg)
    msg = _voice_msg(saved_text="Good morning", saved_lang="en")
    panel._on_translate_voice_message(msg)
    assert len(panel.submitted) == 1
    assert panel.submitted[0][0].provider == "openai"
    assert panel.submitted[0][1] == "Good morning"
    # By default the manual translation of a voice message opens the read-only window and
    # leaves the media row alone, whatever the display setting says.
    assert panel.presented == []
    assert panel.shown == [("TR(Good morning)", "Good morning", False, "551199999@s.whatsapp.net")]


def test_voice_already_in_the_target_language_opens_the_read_only_window():
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR", display="append")
    panel = _FakePanel(translation_cfg=cfg)
    panel._on_translate_voice_message(_voice_msg(saved_text="Bom dia a todos", saved_lang="pt"))
    assert panel.submitted == [] and panel.presented == []
    assert panel.shown == [("Bom dia a todos", "Bom dia a todos", True, "551199999@s.whatsapp.net")]


def test_translate_in_the_message_row_follows_the_row_display_setting():
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR", display="replace")
    panel = _FakePanel(translation_cfg=cfg)
    panel._on_translate_voice_message(_voice_msg(saved_text="Good morning", saved_lang="en"), inline=True)
    assert panel.shown == []
    assert panel.presented[0][2].display == "replace" and panel.presented[0][4] == "TR(Good morning)"
    assert panel.presented[0][5] is True


def test_translate_in_the_row_falls_back_to_append_when_the_setting_is_a_separate_window():
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR", display="separate")
    panel = _FakePanel(translation_cfg=cfg)
    panel._on_translate_voice_message(_voice_msg(saved_text="Good morning", saved_lang="en"), inline=True)
    assert panel.shown == [] and panel.presented[0][2].display == "append"


def test_the_window_is_not_opened_for_a_chat_that_closed_meanwhile():
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR")
    panel = _FakePanel(translation_cfg=cfg)
    panel.conversation = {"remoteJid": "other@s.whatsapp.net"}
    panel._present_voice_translation("551199999@s.whatsapp.net", ("k", "m1"), cfg, "a", "b", _voice_msg(), False)
    assert panel.shown == []


def test_manual_translate_uses_online_ai_provider_chain_when_enabled(monkeypatch):
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR", display="separate")
    panel = _FakePanel(translation_cfg=cfg, saved_keys=("openai", "groq"))
    panel._ai_cfg["enabled"] = True
    msg = _voice_msg()

    class _FakeStore:
        def __init__(self, _dir):
            pass

        def saved(self):
            return {"openai", "groq"}

        def get(self, provider):
            return f"key-{provider}"

    consent_calls = []
    chain_calls = []

    def fake_ask_consent(_parent, _i18n, _app, _cfg, providers, kind, locked, valid=None):
        consent_calls.append((list(providers), kind, locked, valid()))
        return True

    def fake_run_chain(_op, providers, models, _key_for, prepared, _hist, _q, _inst, _prof, **_kw):
        chain_calls.append((list(providers), dict(models), prepared.kind))
        return "Hello from OpenAI", "openai"

    monkeypatch.setattr(ui_voice_translation, "CredentialStore", _FakeStore)
    monkeypatch.setattr(ui_voice_translation, "ask_consent", fake_ask_consent)
    monkeypatch.setattr(ui_voice_translation, "cached_media_path", lambda _t, _id: "fake.msv")
    monkeypatch.setattr(ui_voice_translation, "prepare_media", lambda kind, data, mime, profile: SimpleNamespace(kind=kind, data=data))
    monkeypatch.setattr(ui_voice_translation, "run_chain", fake_run_chain)
    monkeypatch.setattr(ui_voice_translation, "submit", lambda work, done: done(work(), None))
    monkeypatch.setattr(ui_voice_translation.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))

    panel._on_translate_voice_message(msg)

    assert consent_calls == [(["openai", "groq"], "audio", False, True)]
    assert chain_calls and chain_calls[0][0] == ["openai", "groq"]
    assert len(panel.stored) == 1
    assert panel.stored[0][2].backend == stored_transcription.ONLINE_BACKEND
    assert panel.stored[0][2].model_id == "openai"
    assert panel.submitted == [(cfg, "Hello from OpenAI")]
    assert panel.presented == []
    assert panel.shown[-1][0] == "TR(Hello from OpenAI)"


def test_manual_translate_stops_when_ai_consent_declined(monkeypatch):
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR")
    panel = _FakePanel(translation_cfg=cfg, saved_keys=("groq",))
    panel._ai_cfg["enabled"] = True

    class _FakeStore:
        def __init__(self, _dir):
            pass

        def saved(self):
            return {"groq"}

    submitted = []
    monkeypatch.setattr(ui_voice_translation, "CredentialStore", _FakeStore)
    monkeypatch.setattr(ui_voice_translation, "ask_consent", lambda *_a, **_kw: False)
    monkeypatch.setattr(ui_voice_translation, "submit", lambda *_a, **_kw: submitted.append(True))

    panel._on_translate_voice_message(_voice_msg())
    assert submitted == []
    assert panel.presented == []


def test_manual_translate_falls_back_to_local_whisper_for_audio_document_or_offline_ai(monkeypatch):
    cfg = TranslationSettings(provider="openai", model="gpt-4.1-mini", language="pt-BR", display="append")
    panel = _FakePanel(translation_cfg=cfg)
    panel._bulk_result = SimpleNamespace(text="Hola amigo", language="es", is_empty=False)

    class _EmptyStore:
        def __init__(self, _dir):
            pass

        def saved(self):
            return set()

    monkeypatch.setattr(ui_voice_translation, "CredentialStore", _EmptyStore)
    monkeypatch.setattr(ui_voice_translation.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))

    doc_audio = {
        "key": {"remoteJid": "551199999@s.whatsapp.net", "id": "m2", "fromMe": False},
        "messageType": "documentMessage",
        "message": {"documentMessage": {"mimetype": "audio/mpeg"}},
    }
    panel._on_translate_voice_message(doc_audio)

    assert len(panel.stored) == 1
    assert panel.submitted == [(cfg, "Hola amigo")]
    assert panel.presented == []
    assert panel.shown[-1][0] == "TR(Hola amigo)"


def test_maybe_auto_translate_voice_handles_local_and_online_transcriptions(monkeypatch):
    cfg = TranslationSettings(provider="google_web", language="pt-BR", automatic=True)
    panel = _FakePanel(translation_cfg=cfg)
    panel._voice_translation_candidate = lambda _m, _c: True

    monkeypatch.setattr(ui_voice_translation, "translate_chain",
                        lambda _cfg, _key, text, _tok, _others: f"PT({text})")
    monkeypatch.setattr(ui_voice_translation, "submit", lambda work, done: done(work(), None))
    monkeypatch.setattr(ui_voice_translation.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))

    msg = _voice_msg(msg_id="m3", from_me=False)
    # Same language from local Whisper -> skipped.
    panel._maybe_auto_translate_voice("551199999@s.whatsapp.net", msg, SimpleNamespace(text="Bom dia", language="pt"))
    assert panel.presented == []

    # Online AI transcription (`language=None`) -> submitted to configured translator.
    panel._maybe_auto_translate_voice(
        "551199999@s.whatsapp.net",
        msg,
        SimpleNamespace(text="Good evening", language=None),
    )
    assert len(panel.presented) == 1
    assert panel.presented[0][4] == "PT(Good evening)"


def test_voice_translation_modules_are_provider_agnostic_and_privacy_safe():
    for rel in ("client/core/voice_translation.py", "client/ui/conversation_panel/voice_translation.py"):
        source = (ROOT / rel).read_text(encoding="utf-8")
        assert "gemini" not in source.lower(), f"Provider-specific reference found in {rel}"
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "logging"):
                names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                assert not names & {"text", "answer", "result", "msg_id", "jid", "api_key"}, (rel, node.lineno)


def test_auto_translate_voice_skips_messages_that_are_not_candidates(monkeypatch):
    cfg = TranslationSettings(provider="google_web", language="pt-BR", automatic=True)
    panel = _FakePanel(translation_cfg=cfg)
    panel._voice_translation_candidate = lambda _m, _c: False
    sent = []
    monkeypatch.setattr(ui_voice_translation, "submit", lambda *a, **k: sent.append(1))
    panel._maybe_auto_translate_voice("551199999@s.whatsapp.net", _voice_msg(msg_id="old"),
                                      SimpleNamespace(text="Good evening", language="en"))
    assert sent == [] and panel.presented == []


def test_automatic_voice_candidate_applies_the_age_limit_to_real_voice_notes():
    cfg = TranslationSettings(provider="google_web", language="pt-BR", automatic=True, max_age_minutes=5)
    msg = _voice_msg(msg_id="age")
    assert voice_translation.automatic_voice_candidate(msg, cfg, now=1000.0) is False  # no timestamp
    msg["messageTimestamp"] = 900
    assert voice_translation.automatic_voice_candidate(msg, cfg, now=1000.0) is True
    msg["messageTimestamp"] = 100
    assert voice_translation.automatic_voice_candidate(msg, cfg, now=1000.0) is False
    own = _voice_msg(msg_id="mine", from_me=True)
    own["messageTimestamp"] = 900
    assert voice_translation.automatic_voice_candidate(own, cfg, now=1000.0) is False


def test_voice_candidate_accepts_old_backlog_voice_notes():
    cfg = TranslationSettings(provider="google_web", language="pt-BR", automatic=True, max_age_minutes=5)
    panel = _FakePanel(translation_cfg=cfg)
    msg = _voice_msg(msg_id="old")
    msg["messageTimestamp"] = 1
    assert panel._voice_translation_candidate(msg, cfg) is False
    panel._translation_backlog_keys = {message_identity(msg)}
    assert panel._voice_translation_candidate(msg, cfg) is True
