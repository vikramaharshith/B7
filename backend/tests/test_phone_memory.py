import hashlib
import json

from fastapi.testclient import TestClient
import pytest

from app import provider
from app.chat_memory import ChatMemory
from app.deployment import ProductionConfig
from app.main import app

TOKEN, FOREIGN = "a" * 43, "b" * 43
HOST = "b7.example.net"
CONVERSATION = "chat-" + "1" * 32
FACT = "I make miniature book nooks."


@pytest.fixture
def phone(tmp_path, monkeypatch):
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setitem(app.state._state, "phone_memory_only", True)
    monkeypatch.setitem(app.state._state, "production", ProductionConfig(HOST, frozenset({service.owner(TOKEN)})))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    return service, TestClient(app, base_url=f"https://{HOST}")


def send(client, records=(), token=TOKEN, **options):
    headers = {"X-B7-Device-Token": token} if token else {}
    return client.post("/chat", headers=headers, json={
        "message": FACT, "conversation_id": CONVERSATION,
        "phone_memory": {"records": list(records), **options},
    })


def test_cloud_only_has_no_sqlite_writes(phone):
    service, client = phone
    assert send(client).json()["phone_memory"] == {"proposals": [], "recall_terms": []}
    assert client.post("/device/register", headers={"Authorization": "Bearer " + TOKEN}).status_code == 404
    assert client.get("/memory/migration", headers={"Authorization": "Bearer " + TOKEN}).status_code == 404
    assert client.post("/chat", headers={"X-B7-Device-Token": TOKEN}, json={"message": FACT}).status_code == 409
    assert not service.directory.exists()


def test_auth_and_context_bound(phone):
    _, client = phone
    record = {"id": 1, "text": "I use a Dremel for model making", "revision": 1, "category": "fact", "level": 1}
    assert send(client, [record], token=FOREIGN).status_code == 401
    assert send(client, [record], token=None).status_code == 401
    assert send(client, [record] * 4).status_code == 422
    tls_missing = TestClient(app, base_url=f"http://{HOST}")
    assert send(tls_missing, [record]).status_code == 403


def test_models_reason_over_relevant_projection_without_committing(phone, monkeypatch):
    service, client = phone
    monkeypatch.setenv("GROQ_API_KEY", "mock")
    seen = []
    decision = dict(action="SAVE", fact=FACT, category="fact", requires_clarification=False, record=None,
                    evidence=[{"message_id": "current", "start": 0, "end": len(FACT)}])
    choices = [[decision], [dict(decision, fact="I sell lamps.")], [decision], [decision]]

    async def complete(messages):
        seen.append(messages)
        raw = json.dumps({"proposals": choices.pop(0)})
        from types import SimpleNamespace
        return SimpleNamespace(reply="Sounds like a detailed craft.", decisions=raw)

    monkeypatch.setattr(provider, "complete_memory", complete)
    record = {"id": 7, "text": "I build wooden dioramas", "revision": 1, "category": "project", "level": 2}
    sensitive = {**record, "id": 8, "text": "My birthday is in March"}
    result = send(client, [record, sensitive])
    assert result.json()["phone_memory"]["proposals"] == [decision]
    assert "memory_write" not in result.json()
    assert "wooden dioramas" in seen[0][0]["content"] and "birthday" not in seen[0][0]["content"]
    assert send(client).json()["phone_memory"]["proposals"] == []
    assert send(client, allow_writes=False).json()["phone_memory"]["proposals"] == []
    assert send(client, [sensitive]).json()["phone_memory"]["proposals"] == [decision]
    assert not service.directory.exists()


def test_development_http_does_not_relay_saved_projection(phone, monkeypatch):
    monkeypatch.setitem(app.state._state, "production", None)
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    monkeypatch.setenv("GROQ_API_KEY", "mock")

    async def complete(messages):
        from types import SimpleNamespace
        assert "wooden dioramas" not in messages[0]["content"]
        return SimpleNamespace(reply="No saved records were received by the model.", decisions=None)

    monkeypatch.setattr(provider, "complete_memory", complete)
    client = TestClient(app, base_url="http://192.168.1.4", client=("192.168.1.5", 23000))
    record = {"id": 7, "text": "I build wooden dioramas", "revision": 1, "category": "project", "level": 2}
    assert send(client, [record]).status_code == 200


def test_legacy_migration_is_read_only_and_isolated(tmp_path, monkeypatch):
    service = ChatMemory(tmp_path / "legacy")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setitem(app.state._state, "phone_memory_only", False)
    monkeypatch.setitem(app.state._state, "production", None)
    owner = service.owner(TOKEN)
    with service._scope():
        store, _ = service._store(owner)
        record = store.remember(FACT, "fact", "legacy", permanent=True, permanent_confirmed=True)
    path = service.directory / owner / "memory.sqlite3"
    before = hashlib.sha256(path.read_bytes()).digest()
    client = TestClient(app, base_url=f"https://{HOST}")
    assert client.get("/memory/migration", headers={"Authorization": "Bearer " + FOREIGN}).status_code == 401
    result = client.get("/memory/migration", headers={"Authorization": "Bearer " + TOKEN})
    assert result.status_code == 200
    header, item, footer = map(json.loads, result.text.splitlines())
    assert header["owner"] == owner and header["last_id"] == record.id
    assert item["record"]["id"] == record.id and item["record"]["level"] == 5
    assert item["record"]["expires_at"] is None and item["record"]["evidence"][0]["details"]["permanent_confirmation"]
    assert footer == {"complete": 1}
    assert hashlib.sha256(path.read_bytes()).digest() == before
