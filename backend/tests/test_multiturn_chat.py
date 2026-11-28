"""Actual /chat -> provider HTTP boundary -> SQLite; synthetic conversations only."""
import json
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from app import provider
from app.chat_memory import ChatMemory
from app.main import app

NONE = {"action": "NONE", "fact": None, "category": None, "evidence": [],
        "record": None, "requires_clarification": False}
FACT = "I use FreeCAD for design."


@pytest.fixture
def session(tmp_path, monkeypatch, caplog):
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-never-live")
    monkeypatch.setenv("B7_MEMORY_DIAGNOSTICS", "1")
    caplog.set_level("INFO", logger="uvicorn.error")
    captured, failures = [], []
    original = httpx.AsyncClient

    def respond(request):
        payload = json.loads(request.content)
        captured.append(payload)
        reply = f"Answer {len(captured)}"
        decision = dict(NONE)
        if len(captured) == 1:
            decision = {**decision, "action": "SAVE", "fact": FACT, "category": "fact",
                        "evidence": [{"message_id": "current", "start": 0, "end": len(FACT)}]}
        content = reply + "\n<b7-memory>" + json.dumps({"proposals": [decision]}) + "</b7-memory>" if "Exact footer:" in payload["messages"][0]["content"] else reply
        if failures:
            content = failures.pop(0)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})

    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(respond), trust_env=False, **kwargs))
    client = TestClient(app, base_url="https://testserver")
    context = "chat-" + uuid4().hex

    def send(message, history, memory=True, retention="session"):
        return client.post("/chat", headers={"X-B7-Device-Token": "m" * 43} if memory else {}, json={
            "message": message, "history": history[-8:], "conversation_id": context,
            "personality": {"humor": 2}, "behavior": {"history_retention": retention}})

    def records():
        with service._scope():
            return service._store(service.owner("m" * 43))[0].list()

    return send, records, captured, failures, caplog


@pytest.mark.parametrize("turns", [2, 3, 5, 10, 25, 50])
@pytest.mark.parametrize("memory", [False, True])
@pytest.mark.parametrize("retention", ["off", "session"])
def test_consecutive_chat_requests_keep_valid_roles_plain_history_and_memory(session, turns, memory, retention):
    send, records, captured, _, caplog = session
    history, traces = [], []
    for turn in range(turns):
        message = FACT if turn == 0 else f"Which design tool do I use? Turn {turn + 1}"
        expected = history[-8:] if retention == "session" else []
        result = send(message, history, memory, retention)
        assert result.status_code == 200
        body = result.json()
        assert body["reply"] == f"Answer {turn + 1}"
        traces.append(result.headers["X-B7-Request-ID"])
        payload = captured[-1]
        actual_history = [m for m in payload["messages"][:-1] if m["role"] != "system"]
        assert actual_history == expected
        assert all(m["role"] in {"system", "user", "assistant"} for m in payload["messages"])
        assert payload["messages"][-1] == {"role": "user", "content": message}
        assert payload["messages"][0]["content"].count("Exact footer:") == int(memory)
        assert "synthetic-never-live" not in json.dumps(payload) and "m" * 43 not in json.dumps(payload)
        if memory and turn:
            recalled = [m for m in payload["messages"] if m["content"].startswith("Verified persistent user facts")]
            assert len(recalled) == 1 and FACT in recalled[0]["content"]
        history.extend([{"role": "user", "content": message}, {"role": "assistant", "content": body["reply"]}])
    assert len(captured) == turns and len(set(traces)) == turns
    if memory:
        assert len(records()) == 1 and len(records()[0].evidence) == 1
    else:
        assert records() == []
    assert FACT not in caplog.text and "Answer 1" not in caplog.text


def test_first_success_second_schema_failure_retry_keeps_history_and_memory_intact(session):
    send, records, captured, failures, caplog = session
    first = send(FACT, [])
    assert first.status_code == 200
    history = [{"role": "user", "content": FACT}, {"role": "assistant", "content": first.json()["reply"]}]
    before = records()
    # Explicitly inject the upstream fault. This recreates the error path, not
    # evidence that the real model produced this exact content on Pixel.
    failures.append(json.dumps({"proposals": [NONE]}))
    failed = send("Which design tool do I use?", history)
    assert failed.status_code == 502 and failed.headers["X-B7-Provider-Error"] == "structured_schema"
    assert "memory_write" not in failed.json() and records() == before
    assert f"request={failed.headers['X-B7-Request-ID']}" in caplog.text
    assert "'reply': 'missing'" in caplog.text
    assert "'root': 'object'" in caplog.text
    assert "B7 context request=" in caplog.text
    retry = send("Which design tool do I use?", history)
    assert retry.status_code == 200
    # The one-shot previous-operation status legitimately changes on retry;
    # actual conversation and retrieved facts must stay identical.
    assert captured[1]["messages"][1:] == captured[2]["messages"][1:]
    assert '"status": "committed"' in captured[1]["messages"][0]["content"]
    assert 'none_verified_in_this_context' in captured[2]["messages"][0]["content"]
    assert len(history) == 2 and records() == before and len(captured) == 3
