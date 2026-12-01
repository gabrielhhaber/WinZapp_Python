"""HTTP 402 is an account without credit, not a bad request. Reported: the
image description said "The provider rejected the request. Check the model
identifier and settings." while OpenRouter answered 402 three times in a row."""

from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from core.ai_media import auto, usage
from core.ai_media.errors import DescriptionError, status_error
from core.ai_media.service import ChainFailed, _NEXT_PROVIDER, _response_error
from tests.locales import load_strings
from ui.dialogs.ai_text_result_dialog import TextAIResultDialog


def test_402_is_credits():
    assert status_error(402).category == "credits"
    assert status_error(402).key == "ai_error_credits"
    assert status_error(400).category == "request"


def test_credits_move_the_chain_on_and_pause_the_automatic_descriptions():
    assert "credits" in _NEXT_PROVIDER
    assert auto.pauses(DescriptionError("credits"))


@pytest.mark.parametrize(("host", "body", "category"), [
    ("api.groq.com", {"error": {"message":
        "Organization has been restricted because of overdue payment(s). Private detail."}},
     "billing_overdue"),
    ("api.groq.com", {"error": {"message": "Invalid model"}}, "request"),
    ("api.groq.com", {"error": []}, "request"),
    ("api.groq.com", b"unparseable", "request"),
    ("api.groq.com", b"x" * 8193, "request"),
    ("other.example", {"error": {"message":
        "Organization has been restricted because of overdue payment(s)."}}, "request"),
])
def test_groq_billing_block_has_a_safe_specific_error(host, body, category):
    payload = BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    response = SimpleNamespace(status_code=400, headers={}, raw=SimpleNamespace(
        read1=lambda size, **kwargs: payload.read(size)))
    error = _response_error(f"https://{host}/openai/v1/chat/completions", response, lambda: None)
    assert error.key == f"ai_error_{category}"


def test_overdue_billing_is_recorded_and_pauses_automatic_processing_but_allows_fallback():
    assert "billing_overdue" in usage.CATEGORIES
    assert "billing_overdue" in _NEXT_PROVIDER
    assert auto.pauses(DescriptionError("billing_overdue"))


def test_writing_dialog_shows_and_speaks_the_same_localized_billing_reason():
    translations = load_strings("pt-BR")
    displayed, spoken = [], []
    dialog = SimpleNamespace(i18n=SimpleNamespace(t=translations.__getitem__),
                             status=SimpleNamespace(ChangeValue=displayed.append),
                             _speak=spoken.append)
    TextAIResultDialog._show_error(dialog, ChainFailed([("groq", "billing_overdue")]).key)
    assert displayed == spoken
    assert "pagamentos em atraso" in spoken[0]
    assert "forma de pagamento" in spoken[0]
