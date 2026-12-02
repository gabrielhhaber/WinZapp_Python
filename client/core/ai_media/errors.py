import json
import re

from core.bounded_http import BodyTooLarge, HTTPError, read_bounded


class ErrorKey(str):
    """A failure's translation key. ``attempts`` is empty except after a chain
    of providers all failed: then it lists (provider, category) for each, so
    the window can say who failed how while every caller keeps treating the
    value as a plain key."""
    attempts = ()


class DescriptionError(RuntimeError):
    """Safe translation key only; no response bodies, keys or user content."""
    def __init__(self, category, retry_after=None):
        self.category = category
        #: Seconds the provider asked to wait (a ``Retry-After`` header on a
        #: 429/503), or None. Read by ``service.run_chain`` for its one retry.
        self.retry_after = retry_after
        super().__init__(f"ai_error_{category}")

    @property
    def key(self):
        return ErrorKey(str(self))


def parse_retry_after(value):
    """Seconds from a ``Retry-After`` header, or None. Only the delta-seconds
    form: an HTTP date needs the server's clock, and a pause that long is not
    a "short" one anyway."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,6}(\.\d{1,3})?", value.strip()):
        return None
    return float(value)


_MODEL_CODES = frozenset({
    "model_not_found", "model_decommissioned", "model_not_active", "model_not_available",
    "model_not_supported", "not_found_error",
})
_KEY_CODES = frozenset({"invalid_api_key", "api_key_invalid", "invalid_authentication"})
#: Phrases the providers use in the message when they send no code at all.
_MODEL_PHRASES = (
    "is not a valid model", "model not found", "does not exist", "has been decommissioned",
    "no endpoints found", "is not found for api version", "is no longer supported",
)
_KEY_PHRASES = ("api key not valid", "invalid api key", "incorrect api key")


def classify_body(status, body):
    """The specific category a 400/404/422 answer names, or None to keep the
    generic one. ``body`` is the parsed JSON; only the error's code, status and
    message are compared, and nothing from it is ever kept or shown."""
    if status not in (400, 404, 422) or not isinstance(body, dict):
        return None
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    texts = []
    for field in ("code", "type", "status"):
        value = error.get(field)
        if isinstance(value, str):
            texts.append(value.casefold())
    details = error.get("details")
    for detail in details if isinstance(details, list) else ():
        reason = detail.get("reason") if isinstance(detail, dict) else None
        if isinstance(reason, str):
            texts.append(reason.casefold())
    message = error.get("message")
    message = message.casefold() if isinstance(message, str) else ""
    if _KEY_CODES.intersection(texts) or any(p in message for p in _KEY_PHRASES):
        return "authentication"
    if _MODEL_CODES.intersection(texts) or (
            "model" in message and any(p in message for p in _MODEL_PHRASES)):
        return "model"
    if status == 404 and "not_found" in texts:
        return "model"
    return None


def status_error(status, retry_after=None):
    """``retry_after`` (the raw header) is kept only for 429 and 503, the two
    answers that mean "try again shortly"."""
    if status in (429, 503):
        pause = parse_retry_after(retry_after)
        return DescriptionError("quota" if status == 429 else "server", pause)
    if status in (401, 403):
        return DescriptionError("authentication")
    if status == 402:
        # Payment Required: OpenRouter's answer to an account without the
        # credit a request needs. Read as "request" it said "check the model
        # identifier and settings", on a reported log with three 402s in a row.
        return DescriptionError("credits")
    if status >= 500:
        return DescriptionError("server")
    return DescriptionError("request")


def response_error(url, response, check, catalog=False):
    """The error of a refused request. ``catalog`` is the model-list request:
    a 404 there is a wrong address, never "the selected model is gone"."""
    status = response.status_code
    if status in (400, 404, 422):
        # A 400/404 says little by itself: Groq uses 400 for billing blocks and
        # removed models, Gemini for an invalid key. Inspect only a small body
        # and return an allowlisted translation key, never the body itself.
        try:
            body = json.loads(read_bounded(response, 8192, check))
        except (ValueError, TypeError, BodyTooLarge, HTTPError):
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        if (status == 400 and url.startswith("https://api.groq.com/openai/v1/")
                and isinstance(message, str) and message.casefold().startswith(
                    "organization has been restricted because of overdue payment")):
            return DescriptionError("billing_overdue")
        category = classify_body(status, body)
        if category == "model" and not catalog:
            return DescriptionError("model")
        if category == "authentication":
            return DescriptionError("authentication")
    headers = getattr(response, "headers", None) or {}
    return status_error(status, headers.get("Retry-After"))
