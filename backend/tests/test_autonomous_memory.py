"""Real chat/management/SQLite and provider transport, with NO external requests."""
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app import provider
from app.chat_memory import ChatMemory
from app.main import app
from app.memory import StorageBudgetExceeded

A, B = "a" * 43, "b" * 43
NONE = {"action": "NONE", "fact": None, "category": None, "evidence": [],
        "record": None, "requires_clarification": False}


def proposal(text, category="interest", *, message=None, action="SAVE", record=None):
    message = message or text
    start = message.index(text)
    return {"action": action, "fact": text, "category": category,
            "evidence": [{"message_id": "current", "start": start, "end": start + len(text)}],
            "record": record, "requires_clarification": False}


def envelope(*items, reply="That sounds interesting."):
    return json.dumps({"reply": reply, "decisions": {"proposals": list(items or (NONE,))}})


@pytest.fixture
def env(tmp_path, monkeypatch):
    now = [datetime(2026, 1, 1, 12, tzinfo=timezone.utc)]
    root = tmp_path / "memory"
    service = ChatMemory(root, clock=lambda: now[0])
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-offline-test")
    client = TestClient(app, base_url="https://testserver")
    headers = {"Authorization": "Bearer " + A}
    for token in (A, B):
        assert client.post("/device/register", headers={"Authorization": "Bearer " + token}).status_code == 200
    captured, outputs = [], []

    def transport(request):
        captured.append(json.loads(request.content))
        output = outputs.pop(0) if outputs else envelope()
        if isinstance(output, int):
            return httpx.Response(output, json={"error": {"message": "synthetic failure"}})
        content, finish = output if isinstance(output, tuple) else (output, "stop")
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 90, "total_tokens": 990}})

    original = httpx.AsyncClient
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs:
        original(transport=httpx.MockTransport(transport), trust_env=False, **kwargs))

    def send(message, output=None, *, token=A, context=None, history=None):
        if output is not None:
            outputs.append(output)
        return client.post("/chat", headers={"X-B7-Device-Token": token}, json={
            "message": message, "conversation_id": context or "chat-" + uuid4().hex,
            "history": history or [], "behavior": {"history_retention": "off"}})

    def browse(token=A):
        return client.post("/memory/search", headers={"Authorization": "Bearer " + token},
                           json={"level": 1}).json()

    def restart():
        replacement = ChatMemory(root, clock=lambda: now[0])
        monkeypatch.setitem(app.state._state, "memory", replacement)
        return replacement

    return service, client, send, browse, captured, now, restart, headers


@pytest.mark.parametrize("text,category,question", [
    ("I enjoy restoring antique barometers.", "interest", "What do I enjoy restoring?"),
    ("I've been really interested in astronomy lately.", "interest", "What astronomy topics interest me?"),
    ("I’ve been particularly into glass engraving.", "interest", "What do I remember about engraving?"),
    ("I am building an acoustic levitator.", "project", "What am I building?"),
    ("I plan to complete a coast-to-coast unicycle journey.", "goal", "What are my goals?"),
    ("I prefer asymmetric page layouts.", "preference", "What layouts do I prefer?"),
    ("I use FreeCAD for parametric design.", "fact", "What do I use for design?"),
    ("My workshop mascot is a clockwork raven.", "fact", "What is my workshop mascot?"),
    ("Big fan of linocut printmaking!", "interest", "What do I enjoy about linocut printmaking?"),
    ("Paper planners over calendar apps for me.", "preference", "What planners do I prefer?"),
    ("Next milestone on the bench is a modular synthesizer.", "project", "What synthesizer am I building?"),
    ("Finishing the half marathon is the goal.", "goal", "What are my marathon goals?"),
])
def test_ordinary_fact_commits_visible_and_retrieved_after_restart(env, text, category, question):
    _, client, send, browse, captured, _, restart, headers = env
    result = send(text, envelope(proposal(text, category)))
    assert result.status_code == 200
    assert result.json()["memory_write"]["level"] == 1
    assert len(captured) == 1 and "response_format" not in captured[0]
    assert captured[0]["max_completion_tokens"] == 2048
    assert browse()["items"][0]["text"] == text
    assert browse(B)["total"] == 0
    memory_id = result.json()["memory_write"]["id"]
    assert client.get(f"/memory/{memory_id}", headers=headers).json()["text"] == text
    restart()
    result = send(question, history=[])
    assert result.status_code == 200
    persistent = [m for m in captured[-1]["messages"] if m["content"].startswith("Verified persistent user facts")]
    assert text in persistent[0]["content"]
    assert len(captured) == 2
    send(question, token=B)
    assert text not in json.dumps(captured[-1])
    assert A not in json.dumps(captured) and "synthetic-offline-test" not in json.dumps(captured)


@pytest.mark.parametrize("message", ["Hello!", "Could we discuss aerial navigation?",
    "If I liked fencing, would I need a foil?", "I enjoy restoring sundials today.",
    'My friend said "I enjoy restoring sundials."', "I enjoy it.", "Do I enjoy restoring sundials?",
    "No longer interested in restoring sundials."])
def test_none_and_unfit_forced_save_do_not_mutate(env, message):
    _, _, send, browse, captured, *_ = env
    assert send(message).status_code == 200
    assert browse()["total"] == 0
    assert send(message, envelope(proposal(message))).status_code == 200
    assert browse()["total"] == 0
    assert len(captured) == 2


@pytest.mark.parametrize("mutation", ["invented", "offset", "role", "extra", "l5", "delete", "category"])
def test_invalid_proposals_fail_closed(env, mutation):
    _, _, send, browse, *_ = env
    text = "I enjoy restoring sundials."
    p = proposal(text)
    if mutation == "invented": p["fact"] = "I enjoy restoring astrolabes."
    if mutation == "offset": p["evidence"][0]["end"] += 10
    if mutation == "role": p["evidence"][0]["message_id"] = "assistant"
    if mutation == "extra": p["level"] = 5
    if mutation == "l5": p.update(action="SUGGEST_L5", record={"id": 1, "revision": 1})
    if mutation == "delete": p.update(action="DELETE", record={"id": 1, "revision": 1})
    if mutation == "category": p["category"] = "project"
    result = send(text, envelope(p, reply="I've saved that to memory."))
    assert "memory_write" not in result.json()
    assert "I've saved" not in result.json()["reply"]
    assert browse()["total"] == 0


@pytest.mark.parametrize("text", ["My medical diagnosis is diabetes.",
    "My favorite password is synthetic-secret.", "My email is person@example.invalid.",
    "My religion is Christian.", "My home address is 123 Example Avenue."])
def test_privacy_blocks_automatic_storage(env, text):
    _, _, send, browse, *_ = env
    send(text, envelope(proposal(text, "fact")))
    assert browse()["total"] == 0


@pytest.mark.parametrize("output", ['{"reply":', '{"reply":"Hi","reply":"Oops","decisions":{}}',
    envelope(*[proposal("I enjoy restoring sundials.")] * 5), (envelope(proposal("I enjoy restoring sundials.")), "length")])
def test_malformed_or_truncated_no_retry_no_write(env, output):
    _, _, send, browse, captured, *_ = env
    result = send("I enjoy restoring sundials.", output)
    expected = 200 if isinstance(output, str) and '"proposals": [' in output else 502
    assert result.status_code == expected and len(captured) == 1
    assert "memory_write" not in result.json() and browse()["total"] == 0
    assert "I couldn't complete that reply" not in result.text


@pytest.mark.parametrize("status", [429, 500])
def test_provider_failure_no_retry_no_write(env, status):
    _, _, send, browse, captured, *_ = env
    assert send("I enjoy restoring sundials.", status).status_code == 502
    assert len(captured) == 1 and browse()["total"] == 0


def test_multiple_proposals_atomic_failure_and_success(env, monkeypatch):
    service, _, send, browse, *_ = env
    first, second = "I enjoy restoring sundials.", "I prefer matte book covers."
    message = first + " " + second
    output = envelope(proposal(first, message=message), proposal(second, "preference", message=message))
    with service._scope():
        store = service._store(service.owner(A))[0]
    original = store.observe
    calls = []
    def fail_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2: raise StorageBudgetExceeded("synthetic")
        return original(*args, **kwargs)
    monkeypatch.setattr(store, "observe", fail_second)
    result = send(message, output)
    assert "memory_write" not in result.json()
    assert "couldn't save" in result.json()["reply"] and browse()["total"] == 0
    monkeypatch.setattr(store, "observe", original)
    assert "memory_write" in send(message, output).json()
    assert browse()["total"] == 2


def test_scalar_correction_and_cross_device_target(env):
    _, _, send, browse, captured, *_ = env
    first = "My favorite binding style is Coptic."
    record = send(first, envelope(proposal(first, "preference"))).json()["memory_write"]
    text = "My favorite binding style is Japanese."
    message = "Actually, " + text
    ref = {"id": record["id"], "revision": 1}
    output = envelope(proposal(text, "preference", message=message, action="UPDATE", record=ref))
    assert send(message, output, token=B).status_code == 200
    assert browse(B)["total"] == 0
    result = send(message, output)
    assert result.json()["reply"] == "Memory corrected."
    assert result.json()["reset_history"] is True
    assert result.json()["memory_write"]["id"] == record["id"]
    assert browse()["items"][0]["text"] == text
    send("What is my favorite binding style?")
    assert first not in json.dumps(captured[-1]) and text in json.dumps(captured[-1])


def test_recurrence_requires_different_days_contexts_and_feedback_for_l4(env):
    service, _, send, _, _, now, *_ = env
    text = "I enjoy restoring sundials."
    context = "chat-" + "c" * 32
    for _ in range(3): send(text, envelope(proposal(text)), context=context)
    with service._scope(): store = service._store(service.owner(A))[0]
    assert store.list()[0].meaningful_recurrences == 1
    for day in range(1, 18):
        now[0] += timedelta(hours=20)
        send(text, envelope(proposal(text)))
    assert len(store.list()) == 1 and store.list()[0].level == 3
    for _ in range(65):
        now[0] += timedelta(days=1)
        send(text, envelope(proposal(text)))
    assert store.list()[0].level == 3
    store.feedback(store.list()[0].id, True, "feedback-context")
    now[0] += timedelta(days=1)
    send(text, envelope(proposal(text)))
    assert store.list()[0].level == 4 and store.list()[0].expires_at is None
    before = store.list()[0]
    now[0] += timedelta(days=1)
    send(text, envelope(proposal(text)))
    assert store.list()[0] == before


def test_forget_expiry_and_explicit_l5_still_server_owned(env):
    _, client, send, browse, captured, now, _, headers = env
    text = "I enjoy restoring sundials."
    memory_id = send(text, envelope(proposal(text))).json()["memory_write"]["id"]
    before = len(captured)
    assert "forgotten" in send(f"Forget {memory_id}").json()["reply"]
    assert len(captured) == before
    send(text, envelope(proposal(text)))
    assert browse()["total"] == 0  # Persistent opt-out survives model proposal.
    send("Remember this: " + text)
    now[0] += timedelta(days=2)
    send("What do I enjoy restoring?")
    assert text not in json.dumps(captured[-1])
    context = "chat-" + "e" * 32
    pending = send("Always remember this: I prefer quiet workshops", context=context)
    assert "memory_write" not in pending.json()
    confirmed = send("yes", context=context)
    assert confirmed.json()["memory_write"]["level"] == 5
    assert client.get("/memory/export", headers=headers).status_code == 200


def test_completion_preserves_numeric_usage_without_sensitive_fields(env):
    import asyncio
    result = asyncio.run(provider.complete_memory([{"role": "user", "content": "Hi"}]))
    assert result.usage == {"prompt_tokens": 900, "completion_tokens": 90, "total_tokens": 990}


def test_four_distinct_proposals_and_invalid_batch_are_atomic(env):
    _, _, send, browse, *_ = env
    texts = [("I enjoy restoring sundials.", "interest"),
             ("I use KiCad for circuit design.", "fact"),
             ("I prefer matte book covers.", "preference"),
             ("I plan to finish a graphic novella.", "goal")]
    message = " ".join(t for t, _ in texts)
    items = [proposal(t, c, message=message) for t, c in texts]
    bad = [*items[:-1], {**items[-1], "fact": "I own a publishing company."}]
    send(message, envelope(*bad))
    assert browse()["total"] == 0
    send(message, envelope(*items))
    assert browse()["total"] == 4


@pytest.mark.parametrize("level", [4, 5])
def test_autonomous_model_cannot_modify_protected_levels(env, level):
    service, _, send, _, _, _, _, _ = env
    with service._scope():
        store = service._store(service.owner(A))[0]
        original = store.remember("My favorite binding style is Coptic.", "preference", "seed",
                                 permanent=level == 5, permanent_confirmed=level == 5)
    text = "My favorite binding style is Japanese."
    message = "Actually, " + text
    output = envelope(proposal(text, "preference", message=message, action="UPDATE",
                               record={"id": original.id, "revision": original.revision}))
    send(message, output)
    send(original.text, envelope(proposal(original.text, "preference")))
    current = store.get(original.id)
    assert current == original


def test_scalar_conflict_and_ambiguous_update_do_not_change_record(env):
    _, _, send, browse, *_ = env
    first = "My favorite binding style is Coptic."
    record = send(first, envelope(proposal(first, "preference"))).json()["memory_write"]
    second = "My favorite binding style is Japanese."
    send(second, envelope(proposal(second, "preference")))
    send(second, envelope(proposal(second, "preference", action="UPDATE",
                                  record={"id": record["id"], "revision": 1})))
    assert browse()["total"] == 1 and browse()["items"][0]["text"] == first


def test_semantic_category_change_cannot_undo_legacy_forget(env):
    _, _, send, browse, *_ = env
    record = send("Remember this: I like purple").json()["memory_write"]
    send(f"Forget {record['id']}")
    send("I like purple", envelope(proposal("I like purple", "interest")))
    assert browse()["total"] == 0


def test_live_helper_offline_transport_enforces_budget_and_redacts_output(env, monkeypatch, capsys):
    import verify_live_memory
    monkeypatch.setattr("sys.argv", ["verify_live_memory.py", "--live"])
    # env replaces the HTTP transport with MockTransport: never contacts Groq.
    # Its default response is NONE, so the helper must stop after one request.
    assert verify_live_memory.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["requests"] == 1 and report["max_requests"] == 2
    assert report["saved"] is False
    assert "barometers" not in json.dumps(report) and "synthetic-offline-test" not in json.dumps(report)


def test_unknown_grounding_is_rejected_before_sqlite_write(env, monkeypatch):
    from dataclasses import replace
    from app import autonomous_memory
    service, _, send, browse, *_ = env
    text = "I use FreeCAD for mechanical design."
    original = autonomous_memory.ground
    monkeypatch.setattr(autonomous_memory, "ground", lambda message, proposals:
                        tuple(replace(g, sensitivity="unknown") for g in original(message, proposals)))
    with service._scope():
        store = service._store(service.owner(A))[0]

    def unexpected_write(*args, **kwargs):
        pytest.fail("Unknown sensitivity reached SQLite observation")

    monkeypatch.setattr(store, "observe", unexpected_write)
    result = send(text, envelope(proposal(text, "fact")))
    assert result.status_code == 200 and "memory_write" not in result.json()
    assert browse()["total"] == 0


def test_model_cannot_supply_python_fact_classification_flag(env):
    _, _, send, browse, *_ = env
    text = "I use FreeCAD for mechanical design."
    item = proposal(text, "fact")
    item["classified_fact"] = True
    result = send(text, envelope(item))
    assert "memory_write" not in result.json() and browse()["total"] == 0


def test_duplicate_wording_with_different_category_never_creates_second_record(env):
    _, _, send, browse, *_ = env
    text = "Big fan of linocut printmaking."
    first = send(text, envelope(proposal(text))).json()["memory_write"]
    response = send(text, envelope(proposal(text, "preference")))
    assert response.status_code == 200 and "memory_write" not in response.json()
    page = browse()
    assert page["total"] == 1 and page["items"][0]["id"] == first["id"]


@pytest.mark.parametrize("failure", ["invalid_lookup", "sqlite", "sensitive"])
def test_optional_semantic_lookup_preserves_answer_without_exposing_unverified_context(env, monkeypatch, failure):
    import sqlite3

    service, _, send, _, captured, *_ = env
    with service._scope():
        store = service._store(service.owner(A))[0]
        if failure == "sensitive":
            store.remember("My medical treatment involves carving workshops.", "sensitive", "seed",
                           confirm_sensitive=True)
        else:
            store.remember("I enjoy wood carving.", "interest", "seed")
    if failure == "sqlite":
        original_recall = store.recall

        def unavailable(query, **kwargs):
            if kwargs.get("phrases"):
                raise sqlite3.OperationalError("synthetic lookup failure")
            return original_recall(query, **kwargs)

        monkeypatch.setattr(store, "recall", unavailable)
    terms = ["carving", "wood carving", "whittling", "woodcraft"] if failure == "invalid_lookup" else ["carving"]
    reply = "Try a simple beginner project."
    footer = json.dumps({"proposals": [NONE], "recall_terms": terms})
    response = send("Any ideas for whittling?", reply + "\n<b7-memory>" + footer + "</b7-memory>")
    assert response.status_code == 200 and response.json()["reply"] == reply
    assert "memory_write" not in response.json() and len(captured) == 1
    assert "carving" not in json.dumps(captured[0])
