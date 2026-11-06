"""LLM client (OpenAI Chat Completions over HTTPS). The API key never leaves the backend."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from ..config import get_settings


@dataclass
class LLMResult:
    content: str | None
    tool_calls: list[dict] = field(default_factory=list)  # [{id, name, arguments}]
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""
    latency_ms: int = 0


class LLMUnavailable(Exception):
    pass


class LLMClient(Protocol):
    def complete(self, model: str, messages: list[dict], tools: list[dict] | None) -> LLMResult: ...


def provider_error(r: httpx.Response) -> str:
    """The provider's own error message, whatever shape it comes in. OpenAI sends {"error": {"message": ...}};
    Gemini's compatible endpoint can send a list [{"error": {...}}]; others send {"error": "text"} or plain text."""
    try:
        body = r.json()
    except ValueError:
        return r.text.strip()[:200]
    if isinstance(body, list):
        body = body[0] if body else {}
    if not isinstance(body, dict):
        return str(body)[:200]
    err = body.get("error", body)
    if isinstance(err, dict):
        msg = err.get("message") or err.get("status") or ""
    else:
        msg = err
    return str(msg)[:200]


class OpenAIClient:
    def __init__(self, api_key: str, base_url: str, timeout: float):
        self.api_key, self.base_url, self.timeout = api_key, base_url.rstrip("/"), timeout

    def complete(self, model: str, messages: list[dict], tools: list[dict] | None) -> LLMResult:
        body: dict = {"model": model, "messages": messages, "temperature": 0.2}
        from ..config import get_settings
        if get_settings().ai_reasoning_effort:
            body["reasoning_effort"] = get_settings().ai_reasoning_effort
        if tools:
            body |= {"tools": tools, "tool_choice": "auto"}
        t0 = time.monotonic()
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, timeout=self.timeout,
                           headers={"Authorization": f"Bearer {self.api_key}"})
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"network error: {type(exc).__name__}") from exc
        if r.status_code >= 400:
            # never echo the key; the provider's own error message is safe to log and helps diagnose config mistakes
            detail = provider_error(r)
            raise LLMUnavailable(f"provider returned HTTP {r.status_code}: {detail}".rstrip(": "))
        data = r.json()
        msg = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        # extra_content carries provider data that must be sent back unchanged with the call on the next request
        # (Gemini 3's "thought_signature"; requests without it are rejected).
        calls = [{"id": c["id"], "name": c["function"]["name"], "arguments": c["function"].get("arguments") or "{}",
                  **({"extra_content": c["extra_content"]} if c.get("extra_content") else {})}
                 for c in msg.get("tool_calls") or []]
        return LLMResult(msg.get("content"), calls, int(usage.get("prompt_tokens", 0)),
                         int(usage.get("completion_tokens", 0)), data.get("model", model),
                         int((time.monotonic() - t0) * 1000))


_override: LLMClient | None = None


def set_client(client: LLMClient | None) -> None:
    """Tests inject a scripted client here."""
    global _override
    _override = client


def get_client() -> LLMClient | None:
    if _override is not None:
        return _override
    s = get_settings()
    if not s.openai_api_key:
        return None
    return OpenAIClient(s.openai_api_key, s.openai_base_url, s.llm_timeout_seconds)
