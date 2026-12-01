"""The writing help says the provider's name, not its internal id."""

from types import SimpleNamespace

from ui.dialogs.ai_text_result_dialog import TextAIResultDialog


def test_writing_help_says_the_provider_name_not_its_id():
    """The route returns "local_ollama"; the status a screen reader reads says "Ollama"."""
    displayed = []
    dialog = SimpleNamespace(
        i18n=SimpleNamespace(t=lambda key: {"ai_ready": "Ready.", "ai_answered_by": "Answered by {provider}."}[key]),
        _valid=lambda: True,
        session=SimpleNamespace(generation=1, active=SimpleNamespace(check=lambda: None),
                                accept=lambda *args: True),
        _timer=None, _busy=lambda state: None, replace=None,
        result=SimpleNamespace(ChangeValue=lambda text: None),
        status=SimpleNamespace(ChangeValue=displayed.append),
        config={"read_answers": False}, _speak=lambda text: None)
    TextAIResultDialog._complete(dialog, 1, "q", ("Fixed text", "local_ollama"), None)
    TextAIResultDialog._complete(dialog, 1, "q", ("Fixed text", "unknown_id"), None)
    assert displayed == ["Ready. Answered by Ollama.", "Ready. Answered by unknown_id."]
