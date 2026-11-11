"""Backend-only AI provider adapters.

The worker talks to an AI provider only through ``AiProvider``. Tests use
``FakeAiProvider``; production uses ``OpenAiChatProvider`` with the key from
the Doppler-injected ``OPENAI_API_KEY``. Errors carry codes, never the key or
the provider's response body.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from stakes_runtime.config import AiRuntimeSettings

OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"
RETRYABLE_HTTP_STATUSES = frozenset({408, 409, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class AiCompletionRequest:
    model: str
    system_prompt: str
    user_prompt: str
    timeout_seconds: float


@dataclass(frozen=True)
class AiCompletion:
    text: str
    provider: str
    model: str
    request_id: str | None = None
    usage: dict[str, int] = field(default_factory=dict)


class AiProviderError(RuntimeError):
    """A provider call failed; ``code`` is safe to store and display."""

    def __init__(self, code: str, *, retryable: bool) -> None:
        self.code = code
        self.error_code = code
        self.retryable = retryable
        super().__init__(code)


class AiProvider(Protocol):
    name: str

    def complete(self, request: AiCompletionRequest) -> AiCompletion: ...


class FakeAiProvider:
    """Scripted provider for tests; each call consumes one response."""

    name = "fake"

    def __init__(self, responses: Sequence[str | Exception]) -> None:
        self.responses = list(responses)
        self.requests: list[AiCompletionRequest] = []

    def complete(self, request: AiCompletionRequest) -> AiCompletion:
        self.requests.append(request)
        if not self.responses:
            raise AiProviderError("AI_PROVIDER_FAKE_EXHAUSTED", retryable=False)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return AiCompletion(
            text=response,
            provider=self.name,
            model=request.model,
            request_id=f"fake-{len(self.requests)}",
        )


class OpenAiChatProvider:
    """OpenAI Chat Completions with a JSON-object response format."""

    name = "openai"

    def __init__(
        self,
        api_key: str,
        *,
        api_url: str = OPENAI_API_URL,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        if not api_key:
            raise AiProviderError("AI_PROVIDER_KEY_MISSING", retryable=False)
        self._api_key = api_key
        self.api_url = api_url
        self._opener = opener

    def __repr__(self) -> str:
        return f"OpenAiChatProvider(api_url={self.api_url!r})"

    def complete(self, request: AiCompletionRequest) -> AiCompletion:
        body = json.dumps(
            {
                "model": request.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": request.system_prompt},
                    {"role": "user", "content": request.user_prompt},
                ],
            }
        ).encode()
        http_request = Request(
            self.api_url,
            data=body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener(http_request, timeout=request.timeout_seconds) as reply:
                request_id = reply.headers.get("x-request-id")
                payload = json.load(reply)
        except HTTPError as error:
            raise AiProviderError(
                f"AI_PROVIDER_HTTP_{error.code}",
                retryable=error.code in RETRYABLE_HTTP_STATUSES,
            ) from None
        except TimeoutError:
            raise AiProviderError("AI_PROVIDER_TIMEOUT", retryable=True) from None
        except URLError as error:
            code = (
                "AI_PROVIDER_TIMEOUT"
                if isinstance(error.reason, TimeoutError)
                else "AI_PROVIDER_UNREACHABLE"
            )
            raise AiProviderError(code, retryable=True) from None
        except (json.JSONDecodeError, OSError):
            raise AiProviderError(
                "AI_PROVIDER_RESPONSE_INVALID", retryable=True
            ) from None
        try:
            choice = payload["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise AiProviderError(
                "AI_PROVIDER_RESPONSE_INVALID", retryable=True
            ) from None
        if not isinstance(text, str):
            raise AiProviderError("AI_PROVIDER_RESPONSE_INVALID", retryable=True)
        if choice.get("finish_reason") not in (None, "stop"):
            raise AiProviderError("AI_PROVIDER_OUTPUT_TRUNCATED", retryable=False)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return AiCompletion(
            text=text,
            provider=self.name,
            model=str(payload.get("model") or request.model),
            request_id=str(request_id) if request_id else None,
            usage={
                key: value
                for key, value in usage.items()
                if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                and isinstance(value, int)
            },
        )


def default_ai_provider(settings: AiRuntimeSettings) -> AiProvider | None:
    """The configured provider, or ``None`` when AI is off or the key is missing."""

    if not settings.provider_configured:
        return None
    return OpenAiChatProvider(settings.openai_api_key)
