import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest
from app import provider
from app.chat_memory import ChatMemory
from app.main import app


@pytest.fixture
def audit(tmp_path, monkeypatch):
    service = ChatMemory(tmp_path / "memory")
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("B7_MEMORY_DIAGNOSTICS", "1")
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    client = TestClient(app, base_url="http://192.168.4.31:8000", client=("192.168.4.27", 12345))
    token = "u" * 43
    auth = {"Authorization": "Bearer " + token}

    def send(text, context="a"):
        return client.post("/chat", headers={"X-B7-Device-Token": token}, json={
            "message": text, "history": [], "conversation_id": "chat-" + context * 32,
            "behavior": {"history_retention": "off"}})
    return service, client, token, auth, send


@pytest.mark.parametrize("fact", ["I use Blender for modeling", "My favorite snack is popcorn",
    "I read science fiction", "My preferred editor is Neovim", "I prefer tea without sugar",
    "I am learning Spanish", "I want to finish a short film", "I prefer quiet workspaces"])
def test_unrelated_contextual_facts_have_committed_receipts_and_real_management_visibility(audit, fact):
    service, client, token, auth, send = audit
    send(fact)
    response = send("Remember that.")
    assert response.status_code == 200 and response.json()["reply"] == "Memory saved."
    receipt = response.json()["memory_write"]
    assert receipt["level"] == 1
    # Independent SQLite connection, not the store's returned in-memory object.
    with sqlite3.connect(service.directory / service.owner(token) / "memory.sqlite3") as db:
        assert db.execute("SELECT text,level FROM memories WHERE id=?", (receipt["id"],)).fetchone() == (fact, 1)
    page = client.post("/memory/search", headers=auth, json={"level": 1, "query": ""}).json()
    assert page["items"][0]["text"] == fact
    assert page["diagnostics"]["database"] == response.json()["memory_diagnostics"]["database"]
    app.state.memory = ChatMemory(service.directory)
    assert fact in send("What do you remember about me?", context="b").json()["reply"]


def test_uncommitted_fake_result_cannot_produce_success_acknowledgment(audit, monkeypatch):
    service, _, token, _, send = audit
    owner = service.owner(token)
    with service._scope():
        store, commands = service._store(owner)
    # Simulate a broken storage adapter returning a plausible record without committing it.
    from types import SimpleNamespace
    monkeypatch.setattr(commands, "confirm", lambda *args: SimpleNamespace(id=900, text="I use Blender", level=1))
    response = send("Remember this: I use Blender")
    assert response.status_code == 503
    assert "Memory saved" not in response.text
    assert store.list() == []


def test_diagnostics_are_opt_in_private_metadata_and_do_not_log_content(audit, monkeypatch, caplog):
    _, client, token, auth, send = audit
    with caplog.at_level("INFO", logger="uvicorn.error"):
        send("Remember this: I use unique_private_content_sentinel")
        result = client.get("/memory/diagnostics", headers=auth)
        assert result.status_code == 200
        assert client.get("/memory/diagnostics").status_code == 401
        assert "unique_private_content_sentinel" not in caplog.text
        assert token not in caplog.text
        assert "committed" in caplog.text
    monkeypatch.delenv("B7_MEMORY_DIAGNOSTICS")
    assert client.get("/memory/diagnostics", headers=auth).status_code == 404
    assert "memory_diagnostics" not in send("What do you remember about me?").json()
    monkeypatch.delenv("B7_ALLOW_INSECURE_MEMORY_HTTP")
    assert client.get("/memory/diagnostics", headers=auth).status_code == 403


def test_receipt_survives_correction_and_export_delete(audit):
    _, client, _, auth, send = audit
    response = send("Remember this: I use Blender").json()
    memory_id = response["memory_write"]["id"]
    corrected = send(f"Correct {memory_id}: I use Krita").json()
    assert corrected["memory_write"]["id"] == memory_id
    exported = client.get("/memory/export", headers=auth)
    assert "I use Krita" in exported.text
    assert "forgotten" in send(f"Forget {memory_id}").json()["reply"]
    assert client.post("/memory/search", headers=auth, json={}).json()["total"] == 0


def test_relative_database_setting_does_not_depend_on_launcher_directory(tmp_path, monkeypatch):
    from app.main import memory_directory
    monkeypatch.setenv("B7_MEMORY_DIR", "test-memory")
    before = memory_directory()
    monkeypatch.chdir(tmp_path)
    assert memory_directory() == before
    assert before.parent == Path(__file__).resolve().parents[1]
