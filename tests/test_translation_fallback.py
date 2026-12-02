"""Message translation follows the AI media order when its own provider refuses
(core/translation_fallback.py), and only sends text where the person agreed."""

from types import SimpleNamespace

import pytest

from core import translation_fallback as fallback
from core.ai_media import config as ai_config
from core.ai_media.errors import DescriptionError
from core.message_translation import TranslationSettings


def _ai(**saved):
    return ai_config.preferences({"ai_media": {
        "enabled": True, "order": ["groq", "gemini", "openai"], "consented_text": ["gemini"], **saved}})


def _vault(*providers):
    return SimpleNamespace(get=lambda provider: "key" if provider in providers else "")


GROQ = TranslationSettings(provider="groq", model="qwen/qwen3.8-27b", language="Portuguese")


@pytest.mark.parametrize(("category", "switches"), [
    ("billing_overdue", True), ("quota", True), ("model", True), ("authentication", True),
    ("server", True), ("credentials", True), ("cancelled", False), ("limit", False),
    ("busy", False), ("media_size", False),
])
def test_only_the_failures_another_provider_may_not_share_switch(category, switches):
    assert fallback.switches_provider(DescriptionError(category)) is switches
    assert fallback.switches_provider(f"ai_error_{category}") is switches


def test_candidates_follow_the_ai_media_order_without_the_translation_provider():
    ai = _ai()
    assert fallback.candidates(GROQ, ai, lambda p: True)[:2] == ["gemini", "openai"]


def test_candidates_need_a_saved_key_and_ai_media_on():
    assert fallback.candidates(GROQ, _ai(), lambda p: p == "openai") == ["openai"]
    assert fallback.candidates(GROQ, _ai(enabled=False), lambda p: True) == []


@pytest.mark.parametrize("provider", ["local", "deepl", "custom_openai", "ollama", "grok"])
def test_an_engine_that_is_not_a_keyed_ai_provider_is_never_replaced(provider):
    assert fallback.candidates(TranslationSettings(provider=provider), _ai(), lambda p: True) == []


def test_text_only_goes_to_a_provider_the_person_agreed_to():
    ai = _ai()
    vault = _vault("gemini", "openai")
    assert [config.provider for config, _ in fallback.alternates(GROQ, ai, vault)] == ["gemini"]
    assert fallback.awaiting_consent(GROQ, ai, vault) == ["openai"]


def test_an_alternate_uses_its_own_reviewed_model_and_keeps_the_language():
    config = fallback.alternate(GROQ, "gemini")
    assert (config.provider, config.model, config.language) == ("gemini", "gemini-flash-lite-latest", "Portuguese")


def test_a_damaged_key_store_leaves_no_alternates():
    from core.ai_credentials import CredentialError

    def broken(provider):
        raise CredentialError()

    vault = SimpleNamespace(get=broken)
    assert fallback.alternates(GROQ, _ai(), vault) == []
    assert fallback.awaiting_consent(GROQ, _ai(), vault) == []


def _run(monkeypatch, outcomes):
    calls = []

    def fake(config, key, text, token):
        calls.append(config.provider)
        outcome = outcomes[config.provider]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(fallback, "translate", fake)
    token = SimpleNamespace(check=lambda: None)
    others = [(fallback.alternate(GROQ, "gemini"), "k")]
    return calls, lambda: fallback.translate_chain(GROQ, "k", "hello", token, others)


def test_the_first_provider_answering_never_calls_the_others(monkeypatch):
    calls, go = _run(monkeypatch, {"groq": "ola", "gemini": "never"})
    assert go() == "ola" and calls == ["groq"]


def test_a_billing_block_moves_on_to_the_next_provider(monkeypatch):
    calls, go = _run(monkeypatch, {"groq": DescriptionError("billing_overdue"), "gemini": "ola"})
    assert go() == "ola" and calls == ["groq", "gemini"]


def test_a_cancel_is_not_retried_elsewhere(monkeypatch):
    calls, go = _run(monkeypatch, {"groq": DescriptionError("cancelled"), "gemini": "ola"})
    with pytest.raises(DescriptionError) as raised:
        go()
    assert raised.value.category == "cancelled" and calls == ["groq"]


def test_when_none_answers_the_chosen_providers_error_is_the_one_raised(monkeypatch):
    calls, go = _run(monkeypatch, {"groq": DescriptionError("billing_overdue"),
                                   "gemini": DescriptionError("quota")})
    with pytest.raises(DescriptionError) as raised:
        go()
    assert raised.value.category == "billing_overdue" and calls == ["groq", "gemini"]


def test_a_stop_in_the_next_provider_ends_the_chain(monkeypatch):
    calls, go = _run(monkeypatch, {"groq": DescriptionError("quota"), "gemini": DescriptionError("cancelled")})
    with pytest.raises(DescriptionError) as raised:
        go()
    assert raised.value.category == "cancelled"


def test_the_consent_message_exists_in_every_language():
    from tests.locales import load_strings
    for locale in ["pt-BR", "en-US", "es-ES", "ar", "cs", "it", "pl", "pt-PT", "ro", "tr-TR"]:
        text = load_strings(locale)["translation_fallback_consent"]
        assert all(name in text for name in ("{failed}", "{reason}", "{provider}")), locale
