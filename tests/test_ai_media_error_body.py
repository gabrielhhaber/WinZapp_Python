"""A 400/404 from a provider used to say "check the model identifier and
settings" whatever the real cause: a removed model, an invalid key (Gemini
answers 400 for it) or a billing block. The body's code names it."""

from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from core.ai_media import auto, usage
from core.ai_media.diagnostics import _CATEGORIES
from core.ai_media.errors import classify_body, response_error
from core.ai_media.service import _NEXT_PROVIDER, _response_error
from tests.locales import load_strings


def _answer(status, body):
    payload = BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    return SimpleNamespace(status_code=status, headers={}, raw=SimpleNamespace(
        read1=lambda size, **kwargs: payload.read(size)))


@pytest.mark.parametrize(("url", "status", "body", "category"), [
    ("https://api.groq.com/openai/v1/chat/completions", 400,
     {"error": {"message": "The model `x` has been decommissioned", "code": "model_decommissioned"}}, "model"),
    ("https://api.openai.com/v1/chat/completions", 404,
     {"error": {"message": "The model `x` does not exist", "code": "model_not_found"}}, "model"),
    ("https://generativelanguage.googleapis.com/v1beta/models/x:generateContent", 404,
     {"error": {"code": 404, "status": "NOT_FOUND", "message": "models/x is not found for API version v1beta"}},
     "model"),
    ("https://openrouter.ai/api/v1/chat/completions", 400,
     {"error": {"message": "x is not a valid model ID", "code": 400}}, "model"),
    ("https://generativelanguage.googleapis.com/v1beta/models/x:generateContent", 400,
     {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid. Please pass a valid API key.",
                "details": [{"reason": "API_KEY_INVALID"}]}}, "authentication"),
    ("https://api.groq.com/openai/v1/chat/completions", 400,
     {"error": {"message": "Invalid request", "type": "invalid_request_error"}}, "request"),
    ("https://api.groq.com/openai/v1/chat/completions", 400, {"error": []}, "request"),
    ("https://api.groq.com/openai/v1/chat/completions", 400, b"not json", "request"),
    ("https://api.groq.com/openai/v1/chat/completions", 400, b"x" * 9000, "request"),
    ("https://api.openai.com/v1/chat/completions", 500,
     {"error": {"code": "model_not_found"}}, "server"),
])
def test_response_error_names_the_real_cause(url, status, body, category):
    assert _response_error(url, _answer(status, body), lambda: None).key == f"ai_error_{category}"


def test_a_message_that_merely_mentions_a_model_is_not_a_model_error():
    assert classify_body(400, {"error": {"message": "model output is too long"}}) is None
    assert classify_body(200, {"error": {"code": "model_not_found"}}) is None
    assert classify_body(400, None) is None


def test_the_model_category_is_known_everywhere_a_category_is_listed():
    assert "model" in usage.CATEGORIES and "model" in _CATEGORIES and "model" in _NEXT_PROVIDER
    assert auto.pauses(SimpleNamespace(category="model"))


@pytest.mark.parametrize("locale", ["pt-BR", "en-US", "es-ES", "ar", "cs", "it", "pl", "pt-PT", "ro", "tr-TR"])
def test_the_model_message_exists_in_every_language(locale):
    assert load_strings(locale)["ai_error_model"].strip()


def test_a_missing_model_list_is_a_wrong_address_not_a_removed_model():
    body = {"error": {"message": "The model `x` does not exist", "code": "model_not_found"}}
    url = "http://localhost:11434/v1/models"
    assert _response_error(url, _answer(404, body), lambda: None).key == "ai_error_model"
    assert response_error(url, _answer(404, body), lambda: None, catalog=True).key == "ai_error_request"
    key = {"error": {"code": 400, "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}}
    assert response_error(url, _answer(400, key), lambda: None, catalog=True).key == "ai_error_authentication"
