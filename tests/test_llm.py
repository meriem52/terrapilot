import httpx
import pytest

from terrapilot import llm as llm_mod
from terrapilot.llm import GEMINI_BASE_URL, build_llm


def test_gemini_needs_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        build_llm("gemini")


def test_gemini_uses_openai_endpoint_and_retries_on_rate_limit(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}],
                                         "usage": {"prompt_tokens": 12, "completion_tokens": 3}})

    client = build_llm("gemini")
    assert client.model == "gemini-3.8-flash"
    client.http = httpx.Client(base_url=GEMINI_BASE_URL, transport=httpx.MockTransport(handler),
                               headers=dict(client.http.headers))
    assert client.complete("system", [{"role": "user", "content": "hi"}]) == "hello"
    assert len(seen) == 2
    assert str(seen[-1].url) == GEMINI_BASE_URL + "chat/completions"
    assert seen[-1].headers["authorization"] == "Bearer test-key"
    assert (client.usage.input_tokens, client.usage.output_tokens) == (12, 3)
