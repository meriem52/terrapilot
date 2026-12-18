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


def test_read_timeouts_are_retried(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) < 3:
            raise httpx.ReadTimeout("The read operation timed out", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    client = build_llm("gemini")
    client.http = httpx.Client(base_url=GEMINI_BASE_URL, transport=httpx.MockTransport(handler))
    assert client.complete("s", [{"role": "user", "content": "x"}]) == "ok"
    assert len(calls) == 3


def test_daily_quota_stops_without_retrying(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    calls = []
    body = {"error": {"code": 429, "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json=body)

    client = build_llm("gemini")
    client.http = httpx.Client(base_url=GEMINI_BASE_URL, transport=httpx.MockTransport(handler))
    with pytest.raises(llm_mod.QuotaExhausted, match="daily quota"):
        client.complete("s", [{"role": "user", "content": "x"}])
    assert len(calls) == 1


def test_per_minute_limit_waits_the_delay_google_asks_for(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    waits = []
    monkeypatch.setattr(llm_mod.time, "sleep", waits.append)
    responses = [httpx.Response(429, json={"error": {"details": [{"retryDelay": "34s"}]}}),
                 httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})]
    client = build_llm("gemini")
    client.min_interval = 0
    client.http = httpx.Client(base_url=GEMINI_BASE_URL, transport=httpx.MockTransport(lambda r: responses.pop(0)))
    assert client.complete("s", [{"role": "user", "content": "x"}]) == "ok"
    assert 35.0 in waits


def test_groq_provider_and_daily_token_cap(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    seen = []
    msg = "Rate limit reached for model `openai/gpt-oss-120b` on tokens per day (TPD): Limit 200000, Used 199000"

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})
        return httpx.Response(429, json={"error": {"message": msg}}, headers={"retry-after": "60"})

    client = build_llm("groq")
    assert client.model == "openai/gpt-oss-120b"
    client.http = httpx.Client(base_url=llm_mod.GROQ_BASE_URL, transport=httpx.MockTransport(handler),
                               headers=dict(client.http.headers))
    assert client.complete("s", [{"role": "user", "content": "x"}], max_tokens=8000) == "ok"
    import json as _json
    assert _json.loads(seen[0].content)["max_tokens"] == 4096
    assert str(seen[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    with pytest.raises(llm_mod.QuotaExhausted):
        client.complete("s", [{"role": "user", "content": "x"}])
    assert len(seen) == 2
