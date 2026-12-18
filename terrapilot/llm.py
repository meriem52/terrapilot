"""Model clients behind one small interface, so the agent does not depend on a vendor.

* ``AnthropicLLM``: Claude through the Anthropic API.
* ``OpenAICompatibleLLM``: any OpenAI-compatible endpoint: Google Gemini (free key from AI Studio), Groq,
  or an open model served with vLLM / Ollama inside the company network.
* ``ScriptedLLM``: returns canned answers, for tests and offline demos.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Protocol


class LLM(Protocol):
    usage: Usage

    def complete(self, system: str, messages: list[dict[str, str]], max_tokens: int = 8000) -> str: ...


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, inp: int, out: int) -> None:
        self.calls += 1
        self.input_tokens += inp
        self.output_tokens += out


class AnthropicLLM:
    def __init__(self, model: str) -> None:
        import anthropic

        self.client = anthropic.Anthropic()
        self.model = model
        self.usage = Usage()

    def complete(self, system: str, messages: list[dict[str, str]], max_tokens: int = 8000) -> str:
        resp = self.client.messages.create(model=self.model, max_tokens=max_tokens, system=system, messages=messages)
        self.usage.add(resp.usage.input_tokens, resp.usage.output_tokens)
        return "".join(block.text for block in resp.content if block.type == "text")


class QuotaExhausted(RuntimeError):
    """The provider's daily quota is used up: retrying now is pointless."""


def _retry_delay(resp) -> float | None:
    header = resp.headers.get("retry-after")
    if header and header.replace(".", "", 1).isdigit():
        return float(header)
    match = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', resp.text)
    return float(match.group(1)) + 1 if match else None


def _is_daily(resp) -> bool:
    """Gemini says 'PerDay' in the quota id, Groq says 'per day (RPD/TPD)'; both send long retry delays."""
    text = resp.text.lower().replace(" ", "")
    delay = _retry_delay(resp)
    return "perday" in text or (delay is not None and delay > 300)


GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class OpenAICompatibleLLM:
    def __init__(self, model: str, base_url: str, api_key: str | None = None, min_interval: float = 0.0,
                 max_retries: int = 4, max_output_tokens: int | None = None) -> None:
        import httpx

        self.model = model
        self._timeout_errors = (httpx.TimeoutException, httpx.TransportError)
        timeout = float(os.getenv("TERRAPILOT_HTTP_TIMEOUT", "600"))
        self.http = httpx.Client(base_url=base_url, timeout=httpx.Timeout(timeout, connect=30),
                                 headers={"Authorization": f"Bearer {api_key or os.getenv('OPENAI_API_KEY', 'none')}"})
        self.usage = Usage()
        self.min_interval = min_interval  # free tiers allow only a few requests per minute
        self.max_retries = max_retries
        self.max_output_tokens = max_output_tokens  # free tiers cap tokens per minute: keep requests small
        self._last_call = 0.0

    def _post(self, payload: dict):
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                resp = self.http.post("chat/completions", json=payload)
            except self._timeout_errors:
                if attempt == self.max_retries:
                    raise
                time.sleep(min(60, 5 * 2**attempt))
                continue
            if resp.status_code == 429 and _is_daily(resp):
                raise QuotaExhausted("daily quota of the model reached: try again tomorrow, or use another model or key")
            if resp.status_code not in (429, 500, 503) or attempt == self.max_retries:
                if resp.status_code == 429:
                    raise QuotaExhausted("rate limit still exceeded after several retries")
                resp.raise_for_status()
                return resp
            time.sleep(_retry_delay(resp) or min(90, 10 * 2**attempt))
        raise RuntimeError("unreachable")

    def complete(self, system: str, messages: list[dict[str, str]], max_tokens: int = 8000) -> str:
        if self.max_output_tokens:
            max_tokens = min(max_tokens, self.max_output_tokens)
        payload = {"model": self.model, "max_tokens": max_tokens, "temperature": 0,
                   "messages": [{"role": "system", "content": system}, *messages]}
        if os.getenv("TERRAPILOT_REASONING_EFFORT"):  # e.g. "low": faster answers from thinking models
            payload["reasoning_effort"] = os.environ["TERRAPILOT_REASONING_EFFORT"]
        resp = self._post(payload)
        data = resp.json()
        usage = data.get("usage", {})
        self.usage.add(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        return data["choices"][0]["message"]["content"]


@dataclass
class ScriptedLLM:
    responses: list[str]
    usage: Usage = field(default_factory=Usage)
    prompts: list[list[dict[str, str]]] = field(default_factory=list)

    def complete(self, system: str, messages: list[dict[str, str]], max_tokens: int = 8000) -> str:
        self.prompts.append(messages)
        self.usage.add(0, 0)
        if not self.responses:
            raise RuntimeError("ScriptedLLM ran out of responses")
        return self.responses.pop(0)


DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "gemini": "gemini-3.8-flash", "groq": "openai/gpt-oss-120b"}
GROQ_BASE_URL = "https://api.groq.com/openai/v1/"


def build_llm(provider: str, model: str | None = None, base_url: str | None = None) -> LLM:
    model = model or DEFAULT_MODELS.get(provider, "")
    if provider == "anthropic":
        return AnthropicLLM(model)
    if provider == "gemini":
        key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("set GEMINI_API_KEY (free key: https://aistudio.google.com/apikey)")
        interval = float(os.getenv("TERRAPILOT_MIN_SECONDS_BETWEEN_CALLS", "7"))
        return OpenAICompatibleLLM(model, GEMINI_BASE_URL, api_key=key, min_interval=interval)
    if provider == "groq":
        key = os.getenv("GROQ_API_KEY")
        if not key:
            raise RuntimeError("set GROQ_API_KEY (free key: https://console.groq.com/keys)")
        interval = float(os.getenv("TERRAPILOT_MIN_SECONDS_BETWEEN_CALLS", "3"))
        max_out = int(os.getenv("TERRAPILOT_MAX_OUTPUT_TOKENS", "4096"))
        return OpenAICompatibleLLM(model, GROQ_BASE_URL, api_key=key, min_interval=interval, max_output_tokens=max_out)
    if provider in {"openai", "vllm", "ollama"}:
        default = "http://localhost:11434/v1/" if provider == "ollama" else "http://localhost:8000/v1/"
        interval = float(os.getenv("TERRAPILOT_MIN_SECONDS_BETWEEN_CALLS", "0"))
        return OpenAICompatibleLLM(model, base_url or default, min_interval=interval)
    raise ValueError(f"unknown provider: {provider}")
