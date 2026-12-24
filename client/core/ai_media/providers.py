"""Stateless official REST adapters. No uploads, remote threads or auto retries.

Every provider is described by two pure functions: ``build_request`` (what to
send) and ``parse_answer`` (what came back). Nothing here touches the network
or the filesystem, so each provider's payload shape is tested directly.
"""
import base64
import re
from typing import NamedTuple, Optional

from .config import (MAX_OUTPUT_CHARS, PROVIDERS, capability, output_tokens, supports,
                     transcribe_model, valid_model_for)
from . import local_url
from .errors import DescriptionError
from .mistral_ocr import parse_document


class Request(NamedTuple):
    url: str
    headers: dict
    json: Optional[dict] = None
    data: Optional[dict] = None    # form fields of a multipart request
    files: Optional[dict] = None   # file part of a multipart request
    # Sent to this computer: the environment's proxy settings are ignored, so
    # a proxy never sees what goes to a local model (service.post_answer).
    loopback: bool = False


#: Groq documents about 4 MB of base64 for an image in one request (not
#: exercised live here); a larger photo skips Groq instead of failing late.
GROQ_IMAGE_BASE64_LIMIT = 4_000_000
_OPENAI = "https://api.openai.com/v1"
_GEMINI = "https://generativelanguage.googleapis.com/v1beta"
_CLAUDE = "https://api.anthropic.com/v1/messages"
_GROQ = "https://api.groq.com/openai/v1"
_OPENROUTER = "https://openrouter.ai/api/v1"
_MISTRAL = "https://api.mistral.ai/v1"
#: OpenAI-compatible chat endpoints.
_CHAT_BASE = {"groq": _GROQ, "openrouter": _OPENROUTER, "mistral": _MISTRAL}


def _b64(media):
    return base64.b64encode(media.data).decode("ascii")


def _data_url(media):
    return f"data:{media.mime};base64,{_b64(media)}"


def is_transcription(provider, media):
    """Audio goes to a dedicated transcription endpoint where the provider has
    one (OpenAI, Groq, Mistral); Gemini takes audio as ordinary chat input."""
    return media.kind == "audio" and bool(PROVIDERS[provider].transcribe_model)


def _chat_target(provider, key, base_url):
    """(url, headers, loopback) of an OpenAI-compatible chat request. A local
    server is sent a key only when the person saved one for it (``run_chain``
    never hands it another provider's); its address is read strictly here,
    whatever the settings file says."""
    if PROVIDERS[provider].local:
        base = local_url.normalize_url(base_url)
        return f"{base}/chat/completions", local_url.auth_headers(key), local_url.is_loopback_url(base)
    return f"{_CHAT_BASE[provider]}/chat/completions", {"Authorization": f"Bearer {key}"}, False


def _text_parts(provider, media, question):
    """The text payload and the request as plain-text parts, per provider's
    message shape. A text-capable kind (writing
    help) carries no media: the text itself is the payload."""
    text = media.data.decode("utf-8", "replace")
    if provider == "openai":
        return [{"type": "input_text", "text": text},
                {"type": "input_text", "text": question}]
    return [{"type": "text", "text": text}, {"type": "text", "text": question}]


def build_request(provider, model, key, media, history, question, instructions, profile,
                  base_url=""):
    # A video never leaves as a video: prepare_media sends one frame as an image.
    if provider not in PROVIDERS or media.kind == "video" or not supports(provider, media.kind):
        raise DescriptionError("request")
    if not valid_model_for(provider, model):
        raise DescriptionError("request")
    if capability(media.kind) == "text":
        return _text_request(provider, model, key, media, history, question, instructions,
                             base_url)
    if is_transcription(provider, media):
        return _transcription(provider, key, media, model)
    if provider == "mistral" and media.kind == "pdf":
        return Request(f"{_MISTRAL}/ocr", {"Authorization": f"Bearer {key}"},
                       {"model": PROVIDERS[provider].ocr_model,
                        "document": {"type": "document_url", "document_url": _data_url(media)},
                        "include_image_base64": False})
    tokens = output_tokens(provider, media.kind)
    if provider == "openai":
        messages = [{"role": role, "content": text} for role, text in history]
        if media.kind == "pdf":
            part = {"type": "input_file", "filename": media.filename, "file_data": _data_url(media)}
        else:
            part = {"type": "input_image", "image_url": _data_url(media),
                    "detail": "low" if profile == "fast" else "high"}
        messages.append({"role": "user", "content": [part, {"type": "input_text", "text": question}]})
        return Request(f"{_OPENAI}/responses", {"Authorization": f"Bearer {key}"},
                       {"model": model, "store": False, "instructions": instructions,
                        "input": messages, "max_output_tokens": tokens})
    if provider == "gemini":
        contents = [{"role": "model" if role == "assistant" else "user", "parts": [{"text": text}]}
                    for role, text in history]
        contents.append({"role": "user", "parts": [
            {"inline_data": {"mime_type": media.mime, "data": _b64(media)}}, {"text": question}]})
        return Request(f"{_GEMINI}/models/{model}:generateContent", {"x-goog-api-key": key},
                       {"systemInstruction": {"parts": [{"text": instructions}]},
                        "contents": contents, "generationConfig": {"maxOutputTokens": tokens}})
    if provider == "claude":
        messages = [{"role": role, "content": text} for role, text in history]
        block_type = "document" if media.kind == "pdf" else "image"
        block = {"type": block_type,
                 "source": {"type": "base64", "media_type": media.mime, "data": _b64(media)}}
        messages.append({"role": "user", "content": [block, {"type": "text", "text": question}]})
        return Request(_CLAUDE, {"x-api-key": key, "anthropic-version": "2023-06-01"},
                       {"model": model, "max_tokens": tokens, "system": instructions,
                        "messages": messages})
    if provider == "groq" and media.kind in ("image", "sticker") and len(_b64(media)) > GROQ_IMAGE_BASE64_LIMIT:
        raise DescriptionError("request")  # this provider only: the chain moves on to the next
    # Groq, OpenRouter, Mistral and the local servers use chat completions for vision.
    messages = [{"role": "system", "content": instructions}]
    messages += [{"role": role, "content": text} for role, text in history]
    if media.kind == "pdf":
        part = {"type": "file", "file": {"filename": media.filename, "file_data": _data_url(media)}}
    else:
        part = {"type": "image_url", "image_url": (
            _data_url(media) if provider == "mistral" else {"url": _data_url(media)})}
    messages.append({"role": "user", "content": [{"type": "text", "text": question}, part]})
    url, headers, loopback = _chat_target(provider, key, base_url)
    return Request(url, headers, {"model": model, "messages": messages, "max_tokens": tokens},
                   loopback=loopback)


def _text_request(provider, model, key, media, history, question, instructions, base_url=""):
    """Text-only request: the payload plus the question, no inline media, same
    stateless shape as the other kinds."""
    tokens = output_tokens(provider, media.kind)
    parts = _text_parts(provider, media, question)
    if provider == "openai":
        messages = [{"role": role, "content": text} for role, text in history]
        messages.append({"role": "user", "content": parts})
        return Request(f"{_OPENAI}/responses", {"Authorization": f"Bearer {key}"},
                       {"model": model, "store": False, "instructions": instructions,
                        "input": messages, "max_output_tokens": tokens})
    if provider == "gemini":
        payload_text = media.data.decode("utf-8", "replace")
        contents = [{"role": "model" if role == "assistant" else "user", "parts": [{"text": text}]}
                    for role, text in history]
        contents.append({"role": "user", "parts": [{"text": payload_text}, {"text": question}]})
        return Request(f"{_GEMINI}/models/{model}:generateContent", {"x-goog-api-key": key},
                       {"systemInstruction": {"parts": [{"text": instructions}]},
                        "contents": contents, "generationConfig": {"maxOutputTokens": tokens}})
    if provider == "claude":
        messages = [{"role": role, "content": text} for role, text in history]
        messages.append({"role": "user", "content": parts})
        return Request(_CLAUDE, {"x-api-key": key, "anthropic-version": "2023-06-01"},
                       {"model": model, "max_tokens": tokens, "system": instructions,
                        "messages": messages})
    # Groq, OpenRouter, Mistral and the local servers: OpenAI-compatible chat completions.
    messages = [{"role": "system", "content": instructions}]
    messages += [{"role": role, "content": text} for role, text in history]
    messages.append({"role": "user", "content": parts})
    url, headers, loopback = _chat_target(provider, key, base_url)
    return Request(url, headers, {"model": model, "messages": messages, "max_tokens": tokens},
                   loopback=loopback)


def _transcription(provider, key, media, model):
    """Multipart upload. The language is left to the model's own detection: a
    forced language would garble a voice message in any other. ``model`` is
    honoured only when it is one of the provider's voice-message models (the
    provider window's model is for pictures)."""
    model = transcribe_model(provider, model)
    if provider == "mistral":
        # Mistral has no response_format form field.
        base, fields = _MISTRAL, {"model": model}
    else:
        base = _OPENAI if provider == "openai" else _GROQ
        fields = {"model": model, "response_format": "json"}
    return Request(f"{base}/audio/transcriptions", {"Authorization": f"Bearer {key}"},
                   data=fields,
                   files={"file": (media.filename, media.data, media.mime)})


def parse_answer(provider, body, kind):
    try:
        if provider == "mistral" and kind == "audio":
            if body.get("finish_reason") not in (None, "stop"):
                raise DescriptionError("response")
            text = body["text"]
        elif provider == "mistral" and kind == "pdf":
            text = parse_document(body)
        elif provider == "openai" and "text" in body and "output" not in body:
            text = body["text"]  # audio transcription
        elif provider == "openai":
            if body.get("status") in ("incomplete", "failed", "cancelled"):
                raise DescriptionError("response")
            parts = [part for item in body.get("output", []) if item.get("type") == "message"
                     for part in item.get("content", [])]
            if any(p.get("type") == "refusal" for p in parts):
                raise DescriptionError("refusal")
            text = "\n".join(p["text"] for p in parts if p.get("type") == "output_text")
        elif provider == "gemini":
            candidates = body.get("candidates") or []
            if body.get("promptFeedback", {}).get("blockReason") or any(
                c.get("finishReason") in ("SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST")
                for c in candidates
            ):
                raise DescriptionError("refusal")
            if any(c.get("finishReason") == "MAX_TOKENS" for c in candidates):
                raise DescriptionError("response")
            text = "\n".join(p["text"] for c in candidates[:1]
                             for p in c.get("content", {}).get("parts", [])
                             if "text" in p and not p.get("thought"))
        elif provider == "claude":
            if body.get("stop_reason") == "refusal":
                raise DescriptionError("refusal")
            if body.get("stop_reason") == "max_tokens":
                raise DescriptionError("response")
            text = "\n".join(b["text"] for b in body.get("content", []) if b.get("type") == "text")
        elif provider in _CHAT_BASE or provider == "chat_completions" \
                or (provider in PROVIDERS and PROVIDERS[provider].local):
            if "text" in body and "choices" not in body:
                text = body["text"]  # audio transcription
            else:
                choice = body["choices"][0]
                message = choice["message"]
                if message.get("refusal") or choice.get("finish_reason") == "content_filter":
                    raise DescriptionError("refusal")
                # Mistral's enum adds "model_length" and "error": the answer
                # was cut off too, and must not be shown as complete.
                if choice.get("finish_reason") in ("length", "model_length", "error"):
                    raise DescriptionError("response")
                text = message.get("content")
        else:
            raise DescriptionError("request")
        return clean_answer(text, kind)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise DescriptionError("response") from None


_THINKING = re.compile(r"\A\s*<think>.*?</think>\s*", re.DOTALL)


def clean_answer(text, kind):
    """The answer a provider's text becomes: never empty, trimmed, and never
    silently cut where the ending matters. Shared by ``parse_answer`` and the
    streamed answer (``streaming.py``), so both deliver the same text."""
    limit = MAX_OUTPUT_CHARS[kind]
    if not isinstance(text, str):
        raise DescriptionError("response")
    # A local reasoning model (Qwen3, DeepSeek-R1...) may put its thinking
    # first, in think tags; only a block at the very start is the thinking.
    text = _THINKING.sub("", text, count=1)
    if not text.strip():
        raise DescriptionError("response")
    text = text.strip()
    if kind in ("audio", "pdf", "text") and len(text) > limit:
        # A transcript or converted PDF must not lose its ending while
        # being presented as complete. This local limit ends the action.
        raise DescriptionError("output_limit")
    return text[:limit]
