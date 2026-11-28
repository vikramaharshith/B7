"""Real chat paths, synthetic provider boundary; never calls Groq."""
import json
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from app import provider
from app.chat_memory import ChatMemory
from app.main import app

FACT = "I use FreeCAD for design."
SAVE = {"action": "SAVE", "fact": FACT, "category": "fact", "record": None,
        "evidence": [{"message_id": "current", "start": 0, "end": len(FACT)}], "requires_clarification": False}


@pytest.fixture
def boundary(tmp_path, monkeypatch):
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-never-live")
    outputs, captured = [], []
    original = httpx.AsyncClient
    def transport(request):
        payload = json.loads(request.content)
        captured.append(payload)
        # Reproduce the real upstream contract rejection if JSON mode returns.
        if "response_format" in payload:
            return httpx.Response(400, json={"error": {"code": "json_validate_failed"}})
        content, finish = outputs.pop(0)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}]})
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(transport), trust_env=False, **kwargs))
    return service, TestClient(app), outputs, captured


@pytest.mark.parametrize("footer,finish", [("", "stop"), ("<b7-memory>{", "stop"),
    ('<b7-memory>{"proposals":[]}</b7-memory>', "stop"),
    ('<b7-memory>{"proposals":[]}</b7-memory>', "length"),
    ('<b7-memory>{"proposals":[],"proposals":[]}</b7-memory>', "stop")])
def test_memory_failure_never_breaks_complete_reply_or_creates_writes(boundary, footer, finish):
    service, client, outputs, captured = boundary
    outputs.append(("Usable conversational reply.\n" + footer, finish))
    result = client.post('/chat', headers={'X-B7-Device-Token': 'a' * 43}, json={
        'message': FACT, 'conversation_id': 'chat-' + uuid4().hex})
    assert result.status_code == 200
    assert result.json()['reply'] == 'Usable conversational reply.'
    assert 'memory_write' not in result.json() and len(captured) == 1
    assert 'response_format' not in captured[0]
    with service._scope():
        assert service._store(service.owner('a' * 43))[0].list() == []


@pytest.mark.parametrize("new_conversation", [False, True])
def test_ten_conversations_with_memory_and_invalid_extraction(boundary, new_conversation):
    service, client, outputs, captured = boundary
    history, context = [], 'chat-' + uuid4().hex
    for turn in range(10):
        if new_conversation:
            context, history = 'chat-' + uuid4().hex, []
        reply = f'Conversational reply {turn}.'
        footer = json.dumps({'proposals': [SAVE]}) if turn == 0 else '{broken'
        outputs.append((reply + '\n<b7-memory>' + footer + '</b7-memory>', 'stop'))
        message = FACT if turn == 0 else 'Which tool do I use for design?'
        response = client.post('/chat', headers={'X-B7-Device-Token': 'b' * 43}, json={
            'message': message, 'conversation_id': context, 'history': history[-8:]})
        assert response.status_code == 200 and response.json()['reply'] == reply
        if turn:
            assert 'memory_write' not in response.json()
            assert any(m['content'].startswith('Verified persistent user facts') and FACT in m['content']
                       for m in captured[-1]['messages'])
        else:
            assert response.json()['memory_write']['level'] == 1
        history += [{'role': 'user', 'content': message}, {'role': 'assistant', 'content': reply}]
    assert len(captured) == 10 and all('response_format' not in p for p in captured)
    with service._scope():
        records = service._store(service.owner('b' * 43))[0].list()
        assert len(records) == 1 and len(records[0].evidence) == 1
        assert service._store(service.owner('c' * 43))[0].list() == []
