"""Provider errors through real /chat and SQLite, using ONLY an offline HTTP mock."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app import provider
from app.chat_memory import ChatMemory
from app.main import app


FACT = "I enjoy restoring sundials."
PRIVATE = "private-prompt-memory-response-sentinel"


def output(decisions=None):
    return json.dumps({"reply": "That sounds interesting.", "decisions": {"proposals": decisions or [{
        "action": "SAVE", "fact": FACT, "category": "interest",
        "evidence": [{"message_id": "current", "start": 0, "end": len(FACT)}],
        "record": None, "requires_clarification": False}]}})


@pytest.fixture
def env(tmp_path, monkeypatch, caplog):
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key-never-log")
    monkeypatch.setenv("B7_MEMORY_DIAGNOSTICS", "1")
    caplog.set_level("WARNING", logger="uvicorn.error")
    calls = []
    pending = []

    def transport(request):
        calls.append(1)
        response = pending.pop(0)
        if response == "timeout":
            raise httpx.ReadTimeout(PRIVATE, request=request)
        if response == "network":
            raise httpx.ConnectError(PRIVATE, request=request)
        return response

    original = httpx.AsyncClient
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(transport), trust_env=False, **kwargs))
    client = TestClient(app, base_url="https://testserver")
    token = "p" * 43

    def send(response):
        pending.append(response)
        return client.post("/chat", headers={"X-B7-Device-Token": token}, json={
            "message": FACT, "conversation_id": "chat-" + uuid4().hex, "history": []})

    def records():
        with service._scope():
            return service._store(service.owner(token))[0].list()

    return send, records, calls, caplog, token


def success(content=None, finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content or output()},
                                                  "finish_reason": finish}]},
                          headers={"x-request-id": "req_0123456789abcdef"})


def test_structured_success_still_commits_and_returns_verified_receipt(env):
    send, records, calls, caplog, _ = env
    result = send(success())
    assert result.status_code == 200 and len(calls) == 1
    saved = records()[0]
    assert saved.text == FACT
    assert result.json()["memory_write"] == {"id": saved.id, "level": 1}
    assert "B7 provider" not in caplog.text


@pytest.mark.parametrize("scenario,category,status", [
    (429, "rate_limit", 429), (502, "upstream_http", 502), (401, "upstream_http", 401), (504, "timeout", 504),
    ("timeout", "timeout", None), ("network", "network", None),
    ("json", "response_json", 200), ("schema", "response_schema", 200),
])
def test_failed_provider_is_identifiable_private_no_retry_no_write(env, scenario, category, status):
    send, records, calls, caplog, token = env
    if isinstance(scenario, int):
        response = httpx.Response(scenario, json={"error": {"message": PRIVATE}},
            headers={"x-request-id": "req_0123456789abcdef", "retry-after": "120"})
    elif scenario == "json":
        response = httpx.Response(200, text=PRIVATE)
    elif scenario == "schema":
        response = httpx.Response(200, json={"unexpected": PRIVATE})
    else:
        response = scenario
    result = send(response)
    assert result.status_code == 502 and len(calls) == 1 and records() == []
    assert result.headers["X-B7-Provider-Error"] == category
    trace = result.headers["X-B7-Request-ID"]
    assert len(trace) == 32 and f"request={trace}" in caplog.text
    assert f"category={category}" in caplog.text and "outcome=failed" in caplog.text
    assert f"upstream_status={status}" in caplog.text
    if isinstance(scenario, int):
        assert result.headers["Retry-After"] == "120"
        assert "upstream_request_id=req_0123456789abcdef" in caplog.text
        assert "retry_after_seconds=120" in caplog.text
    for secret in (PRIVATE, FACT, token, "synthetic-key-never-log"):
        assert secret not in caplog.text and secret not in result.text
    assert "memory_write" not in result.json()


@pytest.mark.parametrize("content,finish,category", [
    ('{"reply":', "stop", "structured_json"),
    (json.dumps({"reply": "Hi"}), "stop", "structured_schema"),
    ('{"reply":"Hi","reply":"Oops","decisions":{}}', "stop", "structured_json"),
    (json.dumps({"reply": "Hi", "decisions": {"proposals": []}}), "stop", "decision_schema"),
    (output(), "length", "completion_limit"),
])
def test_invalid_structured_content_reports_recovery_or_failure_without_writes(env, content, finish, category):
    send, records, calls, caplog, _ = env
    result = send(success(content, finish))
    recoverable = category in {"structured_schema", "decision_schema"}
    assert result.status_code == (200 if recoverable else 502) and len(calls) == 1 and records() == []
    assert "memory_write" not in result.json()
    assert f"outcome={'ignored' if recoverable else 'failed'}" in caplog.text and f"category={category}" in caplog.text
    assert "upstream_status=200" in caplog.text
    assert "upstream_request_id=req_0123456789abcdef" in caplog.text
    assert FACT not in caplog.text and content not in caplog.text


@pytest.mark.parametrize("value", [None, 42, "Hi", {}, {"reply": None}])
def test_json_without_any_valid_conversational_reply_is_a_failure(env, value):
    send, records, calls, _, _ = env
    result = send(success(json.dumps(value)))
    assert result.status_code == 502 and result.headers["X-B7-Provider-Error"] == "structured_schema"
    assert len(calls) == 1 and records() == [] and "memory_write" not in result.json()


def test_provider_failure_preserves_previous_committed_memory(env):
    send, records, _, _, _ = env
    first = send(success()).json()["memory_write"]
    before = records()
    failed = send(httpx.Response(429, json={"error": PRIVATE}))
    assert failed.status_code == 502 and "memory_write" not in failed.json()
    assert records() == before and before[0].id == first["id"]


def test_recoverable_complete_reply_does_not_execute_untrusted_decisions(env):
    send, records, _, _, _ = env
    envelope = json.loads(output())
    envelope["unexpected"] = "extra model field"
    result = send(success(json.dumps(envelope)))
    assert result.status_code == 200 and result.json()["reply"] == "That sounds interesting."
    assert "memory_write" not in result.json() and records() == []


def test_success_and_failure_have_correlated_request_ids(env):
    send, _, _, caplog, _ = env
    good = send(success())
    assert len(good.headers["X-B7-Request-ID"]) == 32
    assert good.headers["X-B7-Diagnostics"] == "1"
    bad = send(success('{"reply":'))
    assert bad.status_code == 502
    assert f"request={bad.headers['X-B7-Request-ID']}" in caplog.text
    assert good.headers["X-B7-Request-ID"] != bad.headers["X-B7-Request-ID"]


def test_untrusted_diagnostic_headers_never_logged_or_returned(env):
    send, _, _, caplog, _ = env
    result = send(httpx.Response(429, headers={"x-request-id": PRIVATE, "retry-after": PRIVATE}, text=PRIVATE))
    assert "Retry-After" not in result.headers
    assert PRIVATE not in caplog.text and PRIVATE not in result.text
    assert "upstream_request_id=None" in caplog.text and "retry_after_seconds=None" in caplog.text


def test_retry_after_http_date_is_normalized_to_bounded_seconds():
    future = datetime.now(timezone.utc) + timedelta(seconds=120)
    metadata = provider.safe_metadata(httpx.Response(429, headers={"retry-after": format_datetime(future)}))
    assert 118 <= metadata["retry_after_seconds"] <= 120
    for value in ("-1", "999999", "86401", PRIVATE):
        assert provider.safe_metadata(httpx.Response(429, headers={"retry-after": value}))["retry_after_seconds"] is None
    assert provider.safe_metadata(httpx.Response(429, headers={"retry-after": "2.1"}))["retry_after_seconds"] == 3


@pytest.mark.parametrize("code,category", [
    ("json_validate_failed", "structured_rejected"),
    ("context_length_exceeded", "upstream_http"),
    (PRIVATE, "upstream_http"),
])
def test_upstream_error_code_is_allowlisted_without_logging_body(env, code, category):
    send, records, calls, caplog, _ = env
    result = send(httpx.Response(400, json={"error": {"code": code,
                                                    "message": PRIVATE, "failed_generation": FACT}}))
    assert result.status_code == 502 and records() == [] and len(calls) == 1
    assert result.headers["X-B7-Provider-Error"] == category
    assert f"upstream_error_code={code if code != PRIVATE else None}" in caplog.text
    assert PRIVATE not in caplog.text and FACT not in caplog.text


def test_diagnostics_can_be_disabled_without_changing_safe_error_headers(env, monkeypatch):
    send, _, _, caplog, _ = env
    monkeypatch.delenv("B7_MEMORY_DIAGNOSTICS")
    result = send("timeout")
    assert result.headers["X-B7-Provider-Error"] == "timeout"
    assert "B7 provider" not in caplog.text
