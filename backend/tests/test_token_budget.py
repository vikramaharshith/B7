"""Synthetic consecutive-request quota models, never calls Groq."""
import asyncio
import json
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from app import provider, rate_limits
from app.chat_memory import ChatMemory
from app.main import app


def test_second_request_rpm_rejection_with_full_tpm_preserves_memory_and_wait(tmp_path, monkeypatch, caplog):
    now, captured = [0.0], []
    monkeypatch.setattr(rate_limits, "cooldown", rate_limits.Cooldown(lambda: now[0]))
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-budget-key")
    monkeypatch.setenv("B7_MEMORY_DIAGNOSTICS", "1")
    caplog.set_level("INFO", logger="uvicorn.error")
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    original = httpx.AsyncClient
    fact = "I use FreeCAD for design."
    def transport(request):
        payload = json.loads(request.content)
        captured.append(payload)
        assert payload["max_completion_tokens"] == 2048
        assert "max_tokens" not in payload and "response_format" not in payload
        if len(captured) == 2:
            return httpx.Response(429, headers={"x-ratelimit-remaining-requests": "999",
                "x-ratelimit-limit-requests": "1000", "x-ratelimit-remaining-tokens": "8000",
                "x-ratelimit-limit-tokens": "8000", "x-ratelimit-reset-tokens": "1s"}, json={
                "error": {"code": "rate_limit_exceeded", "message":
                "Rate limit reached on requests per minute (RPM): Limit 30, Used 30, Requested 1. "
                "Please try again in 2.1s. private-sentinel"}})
        reply = "Design tool noted."
        if len(captured) == 1:
            proposal = {"action": "SAVE", "fact": fact, "category": "fact", "record": None,
                "evidence": [{"message_id": "current", "start": 0, "end": len(fact)}],
                "requires_clarification": False}
            reply += "\n<b7-memory>" + json.dumps({"proposals": [proposal]}) + "</b7-memory>"
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 100, "total_tokens": 1300}})
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(transport), trust_env=False, **kwargs))
    client, history = TestClient(app, base_url="https://testserver"), []
    context = "chat-" + uuid4().hex
    def send(message):
        return client.post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
            "message": message, "conversation_id": context, "history": history})
    first = send(fact)
    assert first.status_code == 200 and first.json()["memory_write"]["level"] == 1
    history.extend([{"role": "user", "content": fact}, {"role": "assistant", "content": first.json()["reply"]}])
    with service._scope():
        store = service._store(service.owner("a" * 43))[0]
        before = store.list()
    second = send("Which tool do I use?")
    assert second.status_code == 502 and second.headers["Retry-After"] == "3"
    assert second.headers["X-B7-Provider-Error"] == "rate_limit"
    assert "memory_write" not in second.json() and store.list() == before
    assert len(captured) == 2
    assert send("Which tool do I use?").headers["Retry-After"] == "3"
    assert len(captured) == 2  # No hidden retry during cooldown.
    now[0] = 4
    assert send("Which tool do I use?").status_code == 200 and len(captured) == 3
    assert captured[1]["messages"][1:] == captured[2]["messages"][1:]
    assert len(history) == 2 and store.list() == before
    budgets = [rate_limits.request_budget(p["messages"], p["max_completion_tokens"]) for p in captured[:2]]
    assert budgets[1]["estimated_prompt_tokens"] > budgets[0]["estimated_prompt_tokens"]
    assert budgets[0]["estimated_history_tokens"] == 0 < budgets[1]["estimated_history_tokens"]
    assert all(b["estimated_prompt_plus_cap"] == b["estimated_prompt_tokens"] + 2048 for b in budgets)
    assert "phase=send" in caplog.text and "phase=response" in caplog.text and "phase=cooldown" in caplog.text
    for secret in (fact, "synthetic-budget-key", "private-sentinel"):
        assert secret not in caplog.text
    print("SYNTHETIC_CHAT_BUDGETS=" + json.dumps(budgets))


def test_mock_reservation_can_exceed_tpm_on_second_request_without_zero_remaining(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-budget-key")
    original, used, captured = httpx.AsyncClient, [0], []
    def transport(request):
        payload = json.loads(request.content)
        budget = rate_limits.request_budget(payload["messages"], payload["max_completion_tokens"])
        captured.append(budget)
        cost = budget["estimated_prompt_plus_cap"]
        if used[0] + cost > 8000:
            return httpx.Response(429, headers={"x-ratelimit-remaining-tokens": str(8000 - used[0]),
                "x-ratelimit-reset-tokens": "1m"}, json={"error": {"code": "rate_limit_exceeded", "message":
                f"Rate limit reached on tokens per minute (TPM): Limit 8000, Used {used[0]}, Requested {cost}. "
                "Please try again in 1m."}})
        used[0] += cost
        return httpx.Response(200, json={"choices": [{"message": {"content": "synthetic answer"}}]})
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(transport), trust_env=False, **kwargs))
    async def run():
        first = [{"role": "system", "content": "x" * 6000}, {"role": "user", "content": "Hi"}]
        await provider.complete(first)
        second = first + [{"role": "assistant", "content": "y" * 7000}, {"role": "user", "content": "Continue"}]
        with pytest.raises(provider.ProviderUnavailable) as error:
            await provider.complete(second)
        assert error.value.metadata["rate_limits"]["remaining_tokens"] > 0
        assert error.value.metadata["retry_after_seconds"] == 60
    asyncio.run(run())
    assert len(captured) == 2
    assert captured[0]["estimated_prompt_plus_cap"] < 8000
    assert sum(b["estimated_prompt_plus_cap"] for b in captured) > 8000


@pytest.mark.parametrize("message", ["private memory 123", "Please try again in 9s. private", "(RPM): Limit unknown"])
def test_unrecognized_error_text_does_not_become_quota_authority(message):
    assert rate_limits.reported_quota(message) == ({}, None)


def test_retry_after_header_wins_and_invalid_header_allows_reported_wait():
    body = {"error": {"code": "rate_limit_exceeded", "message":
        "Rate limit reached (RPM): Limit 30, Used 30, Requested 1. Please try again in 2s."}}
    assert provider.safe_metadata(httpx.Response(429, headers={"retry-after": "9"}, json=body))["retry_after_seconds"] == 9
    assert provider.safe_metadata(httpx.Response(429, headers={"retry-after": "private"}, json=body))["retry_after_seconds"] == 2
