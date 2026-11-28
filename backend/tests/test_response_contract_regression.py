"""Model follows the exact prompted example; no network or real user data."""
import json
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from app import provider
from app.chat_memory import ChatMemory
from app.main import app
from app.autonomous_memory import ground


@pytest.mark.parametrize("kind", ["none", "save", "invalid"])
def test_prompted_exact_shape_is_accepted_by_real_chat_response_path(tmp_path, monkeypatch, caplog, kind):
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-offline-only")
    monkeypatch.setenv("B7_MEMORY_DIAGNOSTICS", "1")
    caplog.set_level("INFO", logger="uvicorn.error")
    message = "I use FreeCAD for design." if kind == "save" else "Hello"
    calls = []
    original = httpx.AsyncClient

    def transport(request):
        messages = json.loads(request.content)["messages"]
        system = messages[0]["content"]
        footer = system.split("Exact footer: <b7-memory>", 1)[1].split("</b7-memory>", 1)[0]
        template = {"reply": "Natural conversational reply", "decisions": json.loads(footer)}
        if kind == "save":
            fact = ground(message)[0]
            template["decisions"]["proposals"] = [{"action": "SAVE", "fact": fact.fact,
                "category": fact.category, "evidence": [e.model_dump() for e in fact.evidence],
                "record": None, "requires_clarification": False}]
        elif kind == "invalid":
            template["decisions"] = {"proposals": []}  # Invalid memory must not break the reply.
        calls.append(template)
        # Follow the production prompt verbatim, as a model is asked to do.
        content = template["reply"] + "\n<b7-memory>" + json.dumps(template["decisions"]) + "</b7-memory>"
        return httpx.Response(200, json={"choices": [{"message": {"content": content},
                                                    "finish_reason": "stop"}]})

    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kw:
        original(transport=httpx.MockTransport(transport), trust_env=False, **kw))
    result = TestClient(app, base_url="https://testserver").post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
        "message": message, "conversation_id": "chat-" + uuid4().hex})
    assert len(calls) == 1
    trace = result.headers["X-B7-Request-ID"]
    assert len(trace) == 32 and f"request={trace}" in caplog.text
    assert message not in caplog.text and "synthetic-offline-only" not in caplog.text
    if kind == "invalid":
        assert result.status_code == 200
        assert result.json()["reply"] == "Natural conversational reply"
        assert "memory_write" not in result.json()
        with service._scope():
            assert service._store(service.owner("a" * 43))[0].list() == []
        return
    assert result.status_code == 200, result.headers.get("X-B7-Provider-Error")
    assert set(calls[0]) == {"reply", "decisions"}
    assert result.json()["reply"] == calls[0]["reply"]
    with service._scope():
        records = service._store(service.owner("a" * 43))[0].list()
        if kind == "save":
            assert records[0].text == message and len(records) == 1
            assert result.json()["memory_write"] == {"id": records[0].id, "level": 1}
        else:
            assert records == [] and "memory_write" not in result.json()
