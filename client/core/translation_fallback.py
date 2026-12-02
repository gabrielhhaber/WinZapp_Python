"""When the translation's own AI provider refuses, try the next one of the AI
media order, as every other AI action already does (``service.run_chain``).

Pure logic, no wx: the panel decides what to ask the person and what to say.
Only an AI provider with a key is replaced; the offline model, a translation
service and a custom endpoint never are, because the person picked exactly that
engine for what it does or where it runs. The text of a message only goes to a
provider the person agreed to for text (``consented_text``, the list chat
summaries use), so a fallback never sends it anywhere new unasked.
"""
from dataclasses import replace

from core.ai_credentials import CredentialError, store_for_translation
from core.ai_media import config as ai_config
from core.ai_media.errors import DescriptionError
from core.ai_media.service import _NEXT_PROVIDER
from core.message_translation import default_model, translate


def switches_category(category):
    """Whether a failure of this category is one another provider may not
    repeat: the same ones ``run_chain`` moves on from (a key, a quota, a billing
    block, a removed model, a server or network fault), never a cancel or a
    limit."""
    return category in _NEXT_PROVIDER or category == "credentials"


def switches_provider(error):
    """``switches_category`` of a ``DescriptionError``, or of its translation
    key (``"ai_error_quota"``) as the windows receive it."""
    category = getattr(error, "category", None)
    if category is None:
        category = str(error).removeprefix("ai_error_")
    return switches_category(category)


def candidates(config, ai, has_key):
    """The providers, in the person's AI media order, that could translate
    instead of ``config.provider``: AI media on, a saved key, a reviewed light
    text model. Empty unless the translation itself uses a keyed AI provider."""
    if not ai.get("enabled") or config.provider not in ai_config.KEYED_PROVIDERS:
        return []
    return [p for p in ai_config.chain(ai, "text", has_key)
            if p != config.provider and p in ai_config.KEYED_PROVIDERS and default_model(p)]


def agreed(ai, providers):
    """``providers`` the person already agreed to send text to."""
    allowed = set(ai.get("consented_text") or ())
    return [p for p in providers if p in allowed]


def alternate(config, provider):
    """``config`` pointed at ``provider`` and its own reviewed text model."""
    return replace(config, provider=provider, model=default_model(provider),
                   base_url="", model_tested=False)


def key_of(vault, provider):
    return store_for_translation(vault, provider).get(provider)


def alternates(config, ai, vault):
    """``[(config, key)]`` to try after ``config`` fails: agreed providers
    whose key could be read from ``vault`` (the shared credential store). A
    damaged store yields none."""
    try:
        found = agreed(ai, candidates(config, ai, lambda p: bool(key_of(vault, p))))
        return [(alternate(config, p), key_of(vault, p)) for p in found]
    except CredentialError:
        return []


def awaiting_consent(config, ai, vault):
    """The candidates the person has not yet agreed to send text to: the ones
    a failed manual translation offers once, in the AI media order."""
    try:
        ready = candidates(config, ai, lambda p: bool(key_of(vault, p)))
    except CredentialError:
        return []
    return [p for p in ready if p not in agreed(ai, ready)]


def translate_chain(config, key, text, token, others):
    """Translate with ``config``; when its provider refuses for a reason
    another may not share, try ``others`` (``[(config, key)]``) in order.
    Raises the first provider's error when none answers, because that is the
    one the person chose and can act on."""
    try:
        return translate(config, key, text, token)
    except DescriptionError as first:
        if not switches_provider(first):
            raise
        for other, other_key in others:
            token.check()
            try:
                return translate(other, other_key, text, token)
            except DescriptionError as error:
                if not switches_provider(error):
                    raise
        raise first
