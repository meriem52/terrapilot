"""Model clients behind one small interface, so the agent does not depend on a vendor.

* ``AnthropicLLM``: Claude through the Anthropic API.
* ``OpenAICompatibleLLM``: any OpenAI-compatible endpoint, e.g. an open model served with vLLM
  inside the company network.
* ``ScriptedLLM``: returns canned answers, for tests and offline demos.
"""

from __future__ import annotations

import os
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


class OpenAICompatibleLLM:
    def __init__(self, model: str, base_url: str, api_key: str | None = None) -> None:
        import httpx

        self.model = model
        self.http = httpx.Client(base_url=base_url, timeout=300,
                                 headers={"Authorization": f"Bearer {api_key or os.getenv('OPENAI_API_KEY', 'none')}"})
        self.usage = Usage()

    def complete(self, system: str, messages: list[dict[str, str]], max_tokens: int = 8000) -> str:
        payload = {"model": self.model, "max_tokens": max_tokens, "temperature": 0,
                   "messages": [{"role": "system", "content": system}, *messages]}
        resp = self.http.post("/chat/completions", json=payload)
        resp.raise_for_status()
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


def build_llm(provider: str, model: str, base_url: str | None = None) -> LLM:
    if provider == "anthropic":
        return AnthropicLLM(model)
    if provider in {"openai", "vllm"}:
        return OpenAICompatibleLLM(model, base_url or "http://localhost:8000/v1")
    raise ValueError(f"unknown provider: {provider}")
