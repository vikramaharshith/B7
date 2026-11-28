"""Real chat paths, synthetic provider boundary; never calls Groq."""
import json
import sqlite3
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from app import provider
from app import main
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
    return service, TestClient(app, base_url="https://testserver"), outputs, captured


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


@pytest.mark.parametrize("footer", ["", "\n<b7-memory>{broken"])
def test_code_fence_and_literal_footer_marker_are_preserved(boundary, footer):
    _, client, outputs, captured = boundary
    answer = '```html\n<b7-memory>Shown as markup</b7-memory>\n```'
    outputs.append((answer + footer, "stop"))
    response = client.post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
        "message": "Show a fenced HTML example.", "conversation_id": "chat-" + uuid4().hex})
    assert response.status_code == 200 and response.json()["reply"] == answer
    assert "memory_write" not in response.json() and len(captured) == 1


def test_legacy_inline_footer_never_appears_in_the_reply(boundary):
    _, client, outputs, captured = boundary
    outputs.append(("A usable reply. <b7-memory>" + json.dumps({"proposals": [SAVE]}) + "</b7-memory>", "stop"))
    response = client.post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
        "message": FACT, "conversation_id": "chat-" + uuid4().hex})
    assert response.status_code == 200 and response.json()["reply"] == "A usable reply."
    assert response.json()["memory_write"]["level"] == 1 and len(captured) == 1


def unavailable(*args, **kwargs):
    raise sqlite3.OperationalError("synthetic storage fault")


@pytest.mark.parametrize("stage", ["prepare", "settings", "finish"])
def test_normal_reply_survives_storage_fault_without_unverified_write(boundary, monkeypatch, stage):
    service, client, outputs, captured = boundary
    if stage == "settings":
        monkeypatch.setattr(main, "settings_for_chat", unavailable)
    else:
        monkeypatch.setattr(service, stage, unavailable)
    outputs.append(("A usable reply.", "stop"))
    history = [] if stage == "finish" else [{"role": "assistant", "content": "Unverified private history."}]
    response = client.post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
        "message": FACT, "conversation_id": "chat-" + uuid4().hex, "history": history,
        "behavior": {"history_retention": "7d"}})
    assert response.status_code == 200
    assert response.json() == {"reply": "A usable reply.", "mode": "groq", "reset_history": True}
    assert len(captured) == 1
    assert captured[0]["messages"][-1]["content"] == FACT
    assert "Unverified private history." not in json.dumps(captured[0])
    if stage != "finish":
        assert "Exact footer:" not in json.dumps(captured[0])
    with service._scope():
        assert service._store(service.owner("a" * 43))[0].list() == []


@pytest.mark.parametrize("command", ["Remember that", "Stop remembering FreeCAD",
    "Confirm permanent memory", "Yes", "Correct FreeCAD: I use a different tool",
    "I gave up a project", "What do you remember?", "a" * 43])
def test_storage_fault_keeps_private_commands_out_of_provider(boundary, monkeypatch, command):
    service, client, _, captured = boundary
    monkeypatch.setattr(service, "prepare", unavailable)
    response = client.post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
        "message": command, "conversation_id": "chat-" + uuid4().hex})
    assert response.status_code == 503 and not captured


def test_storage_outage_cancels_stale_permanent_confirmation(boundary, monkeypatch):
    service, client, outputs, captured = boundary
    headers = {"X-B7-Device-Token": "a" * 43}
    context = "chat-" + uuid4().hex

    def send(message):
        return client.post("/chat", headers=headers, json={"message": message, "conversation_id": context})

    assert "Confirm permanent memory" in send("Always remember this: " + FACT).json()["reply"]
    with monkeypatch.context() as fault:
        fault.setattr(service, "prepare", unavailable)
        outputs.append(("A usable reply.", "stop"))
        assert send("Explain how to make a design sketch.").json()["reply"] == "A usable reply."
    confirmed = send("Confirm permanent memory")
    assert confirmed.json()["reply"] == "There is no pending memory change to confirm."
    assert "memory_write" not in confirmed.json() and len(captured) == 1
    with service._scope():
        assert service._store(service.owner("a" * 43))[0].list() == []


def test_finalization_failure_with_recall_withholds_unverified_private_context(boundary, monkeypatch):
    service, client, outputs, captured = boundary
    token = "a" * 43
    headers = {"X-B7-Device-Token": token}
    saved = client.post("/chat", headers=headers, json={
        "message": "Remember " + FACT, "conversation_id": "chat-" + uuid4().hex})
    assert saved.status_code == 200
    receipt = saved.json()["memory_write"]
    assert receipt["level"] == 1
    with service._scope():
        record = service._store(service.owner(token))[0].get(receipt["id"])
    assert record is not None and record.text == FACT.removesuffix(".")

    monkeypatch.setattr(service, "finish", unavailable)
    # Echo the stored display text so a reply leak fails the test even when
    # the command parser stripped punctuation from the original message.
    outputs.append((record.text, "stop"))
    response = client.post("/chat", headers=headers, json={
        "message": "Which design tool do I use?", "conversation_id": "chat-" + uuid4().hex})
    assert len(captured) == 1
    [recall] = [message["content"] for message in captured[0]["messages"]
                if message["role"] == "system"
                and message["content"].startswith("Verified persistent user facts")]
    assert json.loads(recall.split("\n", 1)[1]) == [{"text": record.text}]
    assert response.status_code == 200
    assert record.text not in response.text
    assert response.json() == {
        "reply": "I couldn't verify your recent memory changes. Please send your message again.",
        "mode": "groq",
        "reset_history": True,
    }


def test_short_reply_cannot_fail_chat_after_commit(boundary):
    service, client, outputs, captured = boundary
    outputs.append(("It.\n<b7-memory>" + json.dumps({"proposals": [SAVE]}) + "</b7-memory>", "stop"))
    response = client.post("/chat", headers={"X-B7-Device-Token": "a" * 43}, json={
        "message": FACT, "conversation_id": "chat-" + uuid4().hex,
        "behavior": {"history_retention": "24h"}})
    assert response.status_code == 200 and response.json()["reply"] == "It."
    assert not response.json().get("history_allowed", False)
    with service._scope():
        [saved] = service._store(service.owner("a" * 43))[0].list()
    assert response.json()["memory_write"] == {"id": saved.id, "level": 1}
    assert len(captured) == 1
