"""Map provider SDK exceptions onto the LLMError taxonomy.

openai / anthropic SDK errors carry ``status_code``; google-genai's ``APIError``
carries ``code``; langextract wraps the SDK error as
``InferenceRuntimeError(original=...)``. Anything unrecognised passes through
untouched (Temporal's default retry).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from openai import APIConnectionError, APITimeoutError

from domain.exceptions import (
    LLMAuthError,
    LLMBadRequestError,
    LLMError,
    LLMRateLimitedError,
    LLMServiceError,
    LLMTimeoutError,
)

_AUTH_STATUSES = frozenset({401, 402, 403})
_MAX_DEPTH = 5


def _status(exc: BaseException) -> int | None:
    for attr in ("status_code", "code"):
        code = getattr(exc, attr, None)
        if isinstance(code, int) and not isinstance(code, bool):
            return code
    return None


def _provider_message(exc: BaseException) -> str:
    """The provider's own explanation of a 4xx, for humans (one line, capped).

    Only used for bad-request errors: auth messages can echo (masked)
    credentials, so those stay type-only.
    """
    body = getattr(exc, "body", None)
    msg = body.get("error", {}).get("message") if isinstance(body, dict) else None
    text = str(msg or getattr(exc, "message", "") or exc)
    return " ".join(text.split())[:300]


def _classify_status(exc: BaseException) -> LLMError | None:
    code = _status(exc)
    if code in _AUTH_STATUSES:
        return LLMAuthError(
            f"LLM provider rejected the request (HTTP {code}: {type(exc).__name__})"
        )
    if code == 429:
        return LLMRateLimitedError(
            f"LLM provider rate-limited the request (HTTP 429: {type(exc).__name__})"
        )
    if code is not None and code >= 500:
        return LLMServiceError(
            f"LLM provider returned a transient server error (HTTP {code}: {type(exc).__name__})"
        )
    if code is not None and 400 <= code < 500:
        # Request errors cannot be corrected by retrying unchanged input.
        return LLMBadRequestError(
            f"LLM provider rejected the request (HTTP {code}: {type(exc).__name__}): "
            f"{_provider_message(exc)}"
        )
    return None


def classify(exc: BaseException) -> LLMError | None:
    """The typed error for ``exc`` (or one wrapped inside it), or None."""
    cur: BaseException | None = exc
    for _ in range(_MAX_DEPTH):
        if cur is None:
            break
        if isinstance(cur, LLMError):
            return cur
        if isinstance(cur, (APITimeoutError, httpx.TimeoutException)):
            return LLMTimeoutError("LLM provider request timed out.")
        # The ollama client raises the builtin ConnectionError; anthropic wraps httpx's.
        if isinstance(cur, (APIConnectionError, httpx.TransportError, ConnectionError)):
            return LLMServiceError("LLM provider connection failed.")
        typed = _classify_status(cur)
        if typed is not None:
            return typed
        cur = getattr(cur, "original", None) or cur.__cause__
    return None


def user_text(exc: BaseException) -> str:
    """What a chat user may read about a failed answer; the exception itself is only logged.

    Our own LLM errors are written for people, except a bad request: that one quotes
    the provider.
    """
    if isinstance(exc, LLMError) and not isinstance(exc, LLMBadRequestError):
        return str(exc)
    return "Something went wrong while answering. Please try again."


@contextmanager
def translate_provider_errors() -> Iterator[None]:
    """Re-raise provider SDK failures as LLMError subclasses; pass everything else through."""
    try:
        yield
    except LLMError:
        raise
    except Exception as exc:
        typed = classify(exc)
        if typed is None:
            raise
        raise typed from exc
