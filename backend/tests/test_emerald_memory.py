from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app import provider
from app.chat_memory import ChatMemory, extract
from app.main import app
from app.settings_model import DeviceSettings


@pytest.fixture
def env(tmp_path, monkeypatch):
    now = [datetime(2026, 11, 27, 12, tzinfo=timezone.utc)]
    service = ChatMemory(tmp_path / "memory", clock=lambda: now[0])
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    monkeypatch.setenv("GROQ_API_KEY", "backend-test-key")
    captured = []

    async def complete(messages):
        captured.append(messages)
        return ("I have no memory of your past aesthetic choices."
                if "aesthetic" in messages[-1]["content"] else "Emerald green is a nice choice.")

    monkeypatch.setattr(provider, "complete", complete)
    client = TestClient(app, base_url="http://192.168.4.31:8000", client=("192.168.4.27", 12345))
    token = "e" * 43
    management = {"Authorization": "Bearer " + token}
    assert client.post("/device/register", headers=management).status_code == 200
    settings = DeviceSettings().model_dump()

    def send(text, *, identity=token, context="a", history=None):
        return client.post("/chat", headers={"X-B7-Device-Token": identity}, json={
            "message": text, "history": history or [], "conversation_id": "chat-" + context * 32,
            "personality": settings["personality"], "behavior": settings["behavior"],
        })

    return service, client, management, send, settings, captured, now


@pytest.mark.parametrize("retention", ["off", "session", "24h", "7d"])
def test_exact_dialogue_sqlite_l1_page_and_history_free_retrieval(env, retention):
    service, client, auth, send, settings, captured, _ = env
    settings["behavior"]["history_retention"] = retention
    assert client.put("/settings", headers=auth, json=settings).status_code == 200
    first = send("I like emerald green")
    assert first.status_code == 200
    saved = send("Remember that.", history=[{"role": "user", "content": "I like emerald green"},
                                            {"role": "assistant", "content": first.json()["reply"]}])
    assert saved.status_code == 200 and saved.json()["reply"] == "Memory saved."
    page = client.post("/memory/search", headers=auth, json={"level": 1, "query": "", "offset": 0, "limit": 25})
    expected = json.loads((Path(__file__).parent / "fixtures/emerald_l1_page.json").read_text())
    assert page.status_code == 200 and page.json() == expected
    owner = service.owner("e" * 43)
    with sqlite3.connect(service.directory / owner / "memory.sqlite3") as db:
        assert db.execute("SELECT text,category,level FROM memories").fetchall() == [("I like emerald green", "preference", 1)]
    # A new conversation and empty history must retrieve persisted data, not transcript text.
    response = send("What are my past aesthetic choices?", context="b", history=[])
    assert response.status_code == 200
    assert "I like emerald green" in response.json()["reply"]
    assert "no memory" not in response.json()["reply"]
    assert "I like emerald green" in captured[-1][1]["content"]
    assert len(captured[-1]) == 3
    assert client.get("/memory/storage", headers=auth).status_code == 200


def test_explicit_resolution_works_even_without_automatic_extraction(env, monkeypatch):
    import app.chat_memory as memory
    _, client, auth, send, _, _, _ = env
    original = memory.extract
    monkeypatch.setattr(memory, "extract", lambda text: None if text == "I like emerald green" else original(text))
    send("I like emerald green")
    assert client.post("/memory/search", headers=auth, json={"level": 1}).json()["total"] == 0
    assert send("Remember that.").json()["reply"] == "Memory saved."
    assert client.post("/memory/search", headers=auth, json={"level": 1}).json()["total"] == 1


def test_restart_isolation_expiry_and_unrelated_preferences(env):
    service, client, auth, send, _, captured, now = env
    send("I like emerald green")
    send("Remember that.")
    app.state.memory = ChatMemory(service.directory, clock=service.clock)
    assert "I like emerald green" in send("What are my past aesthetic choices?", context="c").json()["reply"]
    send("What are my past aesthetic choices?", identity="f" * 43)
    assert len(captured[-1]) == 2
    other_auth = {"Authorization": "Bearer " + "f" * 43}
    assert client.post("/memory/search", headers=other_auth, json={"level": 1}).json()["total"] == 0
    now[0] += timedelta(hours=24)
    send("What are my past aesthetic choices?", context="d")
    assert len(captured[-1]) == 2
    assert client.post("/memory/search", headers=auth, json={"level": 1}).json()["total"] == 0


@pytest.mark.parametrize("seed_mode", ["explicit", "structured"])
def test_concept_recall_is_bounded_and_does_not_dump_other_preferences(env, monkeypatch, seed_mode):
    service, _, _, send, _, captured, _ = env
    if seed_mode == "structured":
        original = provider.complete

        async def structured(messages):
            reply = await original(messages)
            text = messages[-1]["content"]
            action = {"action": "NONE", "fact": None, "category": None, "evidence": [],
                      "record": None, "requires_clarification": False}
            if text.startswith(("I like ", "I prefer ")):
                action = {"action": "SAVE", "fact": text,
                          "category": "interest" if text.startswith("I like ") else "preference",
                          "evidence": [{"message_id": "current", "start": 0, "end": len(text)}],
                          "record": None, "requires_clarification": False}
            return json.dumps({"reply": reply, "decisions": {"proposals": [action]}})

        monkeypatch.setattr(provider, "complete", structured)
    facts = ["I like " + color for color in ("emerald green", "purple", "blue", "red")]
    for fact in [*facts, "I prefer concise answers"]:
        response = send(("Remember this: " if seed_mode == "explicit" else "") + fact)
        assert response.json()["memory_write"]["level"] == 1
    with service._scope():
        assert len(service._store(service.owner("e" * 43))[0].list()) == 5
    # Literal evidence must outrank the broad preference-category fallback.
    send("What are my aesthetic choices about emerald green purple blue red?")
    blocks = [m["content"] for m in captured[-1] if m["role"] == "system"
              and m["content"].startswith("Verified persistent user facts")]
    assert len(blocks) == 1
    recalled = json.loads(blocks[0].split("\n", 1)[1])
    assert len(recalled) == 3
    assert len(json.dumps(recalled, ensure_ascii=False).encode()) <= 2048
    assert all(item["text"] in facts for item in recalled)
    assert all("concise" not in item["text"] for item in recalled)
    send("How do I bake bread?")
    assert len(captured[-1]) == 2


def test_compound_color_allowlist_does_not_capture_arbitrary_or_sensitive_clauses():
    assert extract("I like emerald green").category == "preference"
    assert extract("I like emerald green and my medical treatments") is None
    assert extract("I like emerald green because of my location") is None
    assert extract("I like emerald green?") is None


@pytest.mark.parametrize("fact,question,term", [
    ("I enjoy woodworking", "Any ideas for a rewarding carpentry project?", "woodworking"),
    ("I enjoy cycling", "Could you suggest a bicycling route?", "cycling"),
])
def test_semantic_paraphrase_recall_after_history_is_cleared(env, monkeypatch, fact, question, term):
    service, _, _, send, _, captured, now = env
    assert send("Remember this: " + fact).json()["memory_write"]["level"] == 1
    assert send("Remember this: I like purple").json()["memory_write"]["level"] == 1
    app.state.memory = ChatMemory(service.directory, clock=service.clock)
    original = provider.complete
    reply = "Try a short beginner-friendly project."

    async def suggested_terms(messages):
        await original(messages)
        return reply + "\n<b7-memory>" + json.dumps({
            "proposals": [{"action": "NONE", "fact": None, "category": None, "evidence": [],
                           "record": None, "requires_clarification": False}],
            "recall_terms": [term],
        }) + "</b7-memory>"

    monkeypatch.setattr(provider, "complete", suggested_terms)
    found = send(question, context="b", history=[])
    assert found.status_code == 200
    assert found.json() == {"reply": reply + "\n\nRelated saved memories:\n- " + fact,
                            "mode": "groq", "history_allowed": True}
    assert len(captured) == 1 and fact not in json.dumps(captured[0])
    other = send(question, context="b", identity="f" * 43, history=[])
    assert other.json()["reply"] == reply
    now[0] += timedelta(hours=24)
    expired = send(question, context="b", history=[])
    assert expired.json()["reply"] == reply
    assert len(captured) == 3
