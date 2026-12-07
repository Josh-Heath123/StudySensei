"""The one OpenAI-compatible adapter, used for every provider (decision 0002).

It sends ``POST {base_url}/chat/completions`` and ``GET {base_url}/models`` with httpx.
It knows nothing about roles, budgets or fallback; the client does.
Error messages never include the key or the prompt.
"""

import asyncio
import json
import re
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.ai.messages import Message, to_wire
from app.ai.routes import Provider
from app.core import clock

# Gemini puts the wait in the error body ("retryDelay": "37s") rather than a header.
_RETRY_DELAY = re.compile(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"')


# finish_reason values (lower-cased) that mean "the model wouldn't answer this": OpenAI's
# content_filter, and Gemini's SAFETY, PROHIBITED_CONTENT, BLOCKLIST, SPII and RECITATION.
REFUSAL_REASONS = frozenset(
    {"content_filter", "safety", "prohibited_content", "blocklist", "spii", "recitation"}
)


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    # "stop" normally; "length" when the reply hit the output limit and was cut off.
    finish_reason: str | None = None

    @property
    def truncated(self) -> bool:
        return self.finish_reason in ("length", "max_tokens", "MAX_TOKENS")

    @property
    def refused(self) -> bool:
        """The model declined to answer: a content or safety filter, or an empty reply."""
        if self.truncated:
            return False
        reason = (self.finish_reason or "").lower()
        return reason in REFUSAL_REASONS or not self.text.strip()

    @property
    def refusal(self) -> str:
        """Why, for ``ai_usage.detail`` (never the reply itself)."""
        reason = (self.finish_reason or "").lower()
        if reason in REFUSAL_REASONS:
            return f"finish_reason {self.finish_reason}"
        return "empty reply"


@dataclass(frozen=True)
class StreamChunk:
    """One event of a streamed reply. Any field may be empty."""

    # Answer text.
    text: str = ""
    # Thinking text (gpt-oss on Groq streams it as ``reasoning``): never shown or kept.
    reasoning: str = ""
    finish_reason: str | None = None
    # Token counts, on the last event when the provider sends them.
    input_tokens: int | None = None
    output_tokens: int | None = None


async def sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """The ``data`` of each server-sent event (multi-line data joined with newlines).

    Comments (``:``), ``event:``, ``id:`` and ``retry:`` lines are skipped.
    """
    data: list[str] = []
    async for line in lines:
        if not line.strip():
            if data:
                yield "\n".join(data)
                data = []
        elif line.startswith("data:"):
            value = line[5:]
            data.append(value[1:] if value.startswith(" ") else value)
    if data:
        yield "\n".join(data)


def _stream_chunk(name: str, data: str) -> StreamChunk:
    try:
        event: Any = json.loads(data)
    except ValueError as exc:
        raise ProviderError(
            f"{name}: a streamed event wasn't JSON", status=502, retry_after=None
        ) from exc
    if isinstance(event, list) and event:
        event = event[0]
    if not isinstance(event, dict):
        raise ProviderError(f"{name}: unexpected streamed event", status=502, retry_after=None)
    error = event.get("error")
    if error:
        message = error.get("message") if isinstance(error, dict) else str(error)
        code = error.get("code") if isinstance(error, dict) else None
        status = code if isinstance(code, int) and 400 <= code < 600 else 502
        text = " ".join(str(message or "error").split())[:MAX_PROVIDER_MESSAGE]
        raise ProviderError(f"{name}: error in the stream: {text}", status=status, retry_after=None)
    usage = event.get("usage") or (event.get("x_groq") or {}).get("usage") or {}
    text, reasoning, finish = "", "", None
    for choice in event.get("choices") or []:
        delta = choice.get("delta") or {}
        text += delta.get("content") or ""
        reasoning += delta.get("reasoning") or delta.get("reasoning_content") or ""
        finish = choice.get("finish_reason") or finish
    return StreamChunk(
        text=text,
        reasoning=reasoning,
        finish_reason=finish,
        input_tokens=int(usage["prompt_tokens"])
        if usage.get("prompt_tokens") is not None
        else None,
        output_tokens=(
            int(usage["completion_tokens"]) if usage.get("completion_tokens") is not None else None
        ),
    )


class ProviderError(Exception):
    """A failed request. ``retryable`` for 429, 5xx, timeouts and lost connections."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None,
        retry_after: float | None,
        timed_out: bool = False,
        invalid_output: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.timed_out = timed_out
        # The model ran but couldn't produce valid JSON in JSON mode (Groq's 400
        # json_validate_failed): another model may (ADR 0036).
        self.invalid_output = invalid_output

    @property
    def rate_limited(self) -> bool:
        return self.status == 429

    @property
    def overloaded(self) -> bool:
        """503: the model is too busy right now ("high demand"); it didn't run the request."""
        return self.status == 503

    @property
    def too_large(self) -> bool:
        """413: over this model's limits (Groq: tokens a minute). Another model may take it."""
        return self.status == 413

    @property
    def turned_away(self) -> bool:
        """Refused before running (429, 503 or 413): no quota used, and another model may
        take it. These don't count toward a ``CallBudget``'s limit (ADRs 0008, 0009)."""
        return self.rate_limited or self.overloaded or self.too_large

    @property
    def retryable(self) -> bool:
        return self.status is None or self.status == 429 or self.status >= 500


def retry_after_seconds(response: httpx.Response, now: datetime | None = None) -> float | None:
    """Seconds to wait from a Retry-After header (seconds or HTTP date), or Gemini's retryDelay."""
    header = response.headers.get("retry-after")
    if header:
        header = header.strip()
        try:
            return max(0.0, float(header))
        except ValueError:
            pass
        try:
            when = parsedate_to_datetime(header)
        except (TypeError, ValueError):
            when = None
        if when is not None:
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            return max(0.0, (when - (now or clock.now())).total_seconds())
    match = _RETRY_DELAY.search(response.text)
    return float(match.group(1)) if match else None


def _url(provider: Provider, path: str) -> str:
    return provider.base_url.rstrip("/") + "/" + path


def _headers(provider: Provider) -> dict[str, str]:
    if provider.api_key is None:
        return {}
    return {"Authorization": f"Bearer {provider.api_key.get_secret_value()}"}


MAX_PROVIDER_MESSAGE = 300


def provider_message(response: httpx.Response) -> str | None:
    """The ``error.message`` from an error body, trimmed; nothing else from the response.

    OpenAI-style bodies are ``{"error": {"message": ...}}``; Gemini's compatibility layer
    sometimes wraps that in a list. The request and headers are never included.
    """
    try:
        body: Any = response.json()
    except ValueError:
        return None
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    if not isinstance(message, str) or not message.strip():
        return None
    message = " ".join(message.split())
    if len(message) > MAX_PROVIDER_MESSAGE:
        message = message[: MAX_PROVIDER_MESSAGE - 1].rstrip() + "…"
    return message


JSON_FAILED_CODE = "json_validate_failed"
_JSON_FAILED_MESSAGES = ("failed to generate json", "failed to validate json")


def failed_json(response: httpx.Response) -> bool:
    """A 400 saying the model couldn't produce valid JSON in JSON mode: Groq's
    ``json_validate_failed`` code, or its "Failed to generate/validate JSON" message."""
    if response.status_code != 400:
        return False
    try:
        body: Any = response.json()
    except ValueError:
        return False
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return False
    if error.get("code") == JSON_FAILED_CODE:
        return True
    message = error.get("message")
    return isinstance(message, str) and message.lower().startswith(_JSON_FAILED_MESSAGES)


def http_error(name: str, response: httpx.Response) -> str:
    """``"gemini: HTTP 400: Thinking level MINIMAL is not supported…"``."""
    message = provider_message(response)
    base = f"{name}: HTTP {response.status_code}"
    return f"{base}: {message}" if message else base


def _model_id(raw: str) -> str:
    # Gemini lists "models/gemini-…"; requests take the bare ID.
    return raw.removeprefix("models/")


class OpenAICompatAdapter:
    def __init__(self, provider: Provider, http: httpx.AsyncClient) -> None:
        self.provider = provider
        self._http = http

    async def _send(
        self, method: str, path: str, body: dict[str, Any] | None, deadline: float | None = None
    ) -> Any:
        """One request. ``deadline`` caps the whole call in seconds (connect + wait + read)."""
        name = self.provider.name
        try:
            async with asyncio.timeout(deadline):
                response = await self._http.request(
                    method, _url(self.provider, path), json=body, headers=_headers(self.provider)
                )
        except (httpx.TimeoutException, TimeoutError) as exc:
            phase = "connecting" if isinstance(exc, httpx.ConnectTimeout) else "waiting for a reply"
            raise ProviderError(
                f"{name}: timed out {phase}", status=None, retry_after=None, timed_out=True
            ) from exc
        except httpx.TransportError as exc:
            raise ProviderError(
                f"{name}: couldn't connect ({type(exc).__name__})", status=None, retry_after=None
            ) from exc
        if response.status_code >= 400:
            raise ProviderError(
                http_error(name, response),
                status=response.status_code,
                retry_after=retry_after_seconds(response),
                invalid_output=failed_json(response),
            )
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderError(f"{name}: reply wasn't JSON", status=502, retry_after=None) from exc

    async def complete(
        self,
        model: str,
        messages: list[Message],
        *,
        json_mode: bool = False,
        reasoning_effort: str | None = None,
        deadline: float | None = None,
    ) -> Completion:
        """Send ``reasoning_effort`` as given (None leaves it out): see ``routes.wire_effort``."""
        body: dict[str, Any] = {"model": model, "messages": [to_wire(m) for m in messages]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if reasoning_effort is not None:
            body["reasoning_effort"] = reasoning_effort
        data = await self._send("POST", "chat/completions", body, deadline)
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                f"{self.provider.name}: unexpected reply shape", status=502, retry_after=None
            ) from exc
        usage = data.get("usage") or {}
        return Completion(
            text=str(text),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            finish_reason=choice.get("finish_reason"),
        )

    async def stream(
        self,
        model: str,
        messages: list[Message],
        *,
        reasoning_effort: str | None = None,
    ) -> AsyncGenerator[StreamChunk]:
        """``stream: true``: the reply as it's written, one ``StreamChunk`` per SSE event.

        Raises ``ProviderError`` for an HTTP error (before anything is yielded), an error
        event, a timeout or a lost connection (at any point). The httpx response is
        closed when the iteration ends or is closed, so stopping it stops the provider.
        """
        body: dict[str, Any] = {
            "model": model,
            "messages": [to_wire(m) for m in messages],
            "stream": True,
            # The last event carries the token counts (Groq also puts them in x_groq).
            "stream_options": {"include_usage": True},
        }
        if reasoning_effort is not None:
            body["reasoning_effort"] = reasoning_effort
        name = self.provider.name
        try:
            async with self._http.stream(
                "POST",
                _url(self.provider, "chat/completions"),
                json=body,
                headers=_headers(self.provider),
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise ProviderError(
                        http_error(name, response),
                        status=response.status_code,
                        retry_after=retry_after_seconds(response),
                    )
                async for data in sse_data(response.aiter_lines()):
                    if data.strip() == "[DONE]":
                        break
                    yield _stream_chunk(name, data)
        except (httpx.TimeoutException, TimeoutError) as exc:
            phase = "connecting" if isinstance(exc, httpx.ConnectTimeout) else "waiting for a reply"
            raise ProviderError(
                f"{name}: timed out {phase}", status=None, retry_after=None, timed_out=True
            ) from exc
        except httpx.TransportError as exc:
            raise ProviderError(
                f"{name}: the connection was lost ({type(exc).__name__})",
                status=None,
                retry_after=None,
            ) from exc

    async def list_models(self, deadline: float | None = None) -> list[str]:
        data = await self._send("GET", "models", None, deadline)
        return sorted(_model_id(str(item["id"])) for item in data.get("data", []))
