from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import provider
from app.chat_memory import ChatMemory, extract
from app.main import app
from app.memory import MemoryStore, StorageBudgetExceeded

TOKEN_A = "a" * 43
TOKEN_B = "b" * 43


class Clock:
    def __init__(self):
        self.value = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)

    def __call__(self):
        return self.value


def conversation():
    return "chat-" + uuid4().hex


@pytest.fixture
def setup(tmp_path, monkeypatch):
    clock = Clock()
    service = ChatMemory(tmp_path / "private-memory", clock=clock)
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    client = TestClient(app, base_url="https://testserver")
    context = conversation()

    def send(message, *, token=TOKEN_A, context_id=context, history=None, **extra):
        payload = {"message": message, "history": history or [], **extra}
        if context_id is not None:
            payload["conversation_id"] = context_id
        headers = {"X-B7-Device-Token": token} if token is not None else {}
        return client.post("/chat", json=payload, headers=headers)

    return service, clock, send


def store_for(service, token=TOKEN_A):
    with service._scope():
        return service._store(service.owner(token))[0]


def capture_provider(monkeypatch):
    messages = []
    monkeypatch.setenv("GROQ_API_KEY", "backend-test-key")

    async def complete(payload):
        messages.append(payload)
        return "Here is some advice."

    monkeypatch.setattr(provider, "complete", complete)
    return messages


def test_exact_purple_dialogue_resolves_pronoun_and_keeps_conservative_level(setup, monkeypatch):
    service, clock, send = setup
    captured = capture_provider(monkeypatch)

    async def model(payload):
        captured.append(payload)
        return "Purple is a solid choice." if payload[-1]["content"] == "I like purple" else "I don't have persistent memory."

    monkeypatch.setattr(provider, "complete", model)
    first = send("I like purple")
    assert first.json()["reply"] == "Purple is a solid choice."
    second = send("aren't you gonna remember that", history=[
        {"role": "user", "content": "I like purple"},
        {"role": "assistant", "content": first.json()["reply"]},
    ])
    third = send("remember it")  # Native app clears outgoing history after memory-control replies.
    assert third.json()["reply"] == "Memory saved."
    memories = store_for(service).list()
    assert len(memories) == 1 and memories[0].text == "I like purple"
    assert memories[0].category == "preference" and memories[0].level == 1
    assert memories[0].expires_at == clock.value + timedelta(hours=24)
    assert "don't have persistent memory" not in second.json()["reply"]
    assert len(captured) == 1


@pytest.mark.parametrize("command", ["remember it", "Remember that.", "Save that!", "don't forget what I said", "don't forget what I just said", "Remember this", "remember that I like purple"])
def test_contextual_save_aliases_are_meaningful_and_do_not_reinforce_same_day(setup, command):
    service, _, send = setup
    send("I like purple")
    response = send(command)
    assert response.json()["reply"] == "Memory saved."
    memory, = store_for(service).list()
    assert memory.text == "I like purple" and memory.category == "preference"
    assert memory.level == 1 and memory.meaningful_recurrences == 1


@pytest.mark.parametrize("preceding", [None, "I like purple and green", "I like purple. I also like green.",
                                        "I like medical treatments", "I like my password", "I like it", "What do you think?"])
def test_unresolved_ambiguous_or_sensitive_reference_requests_one_clarification(setup, preceding):
    service, _, send = setup
    if preceding:
        send(preceding)
    before = store_for(service).list()
    response = send("remember it", history=[{"role": "assistant", "content": "I like purple"},
                                           {"role": "user", "content": "I like chess"}])
    assert response.json()["reply"] == "What should I remember? Please include the fact."
    assert store_for(service).list() == before


def test_unrelated_or_sensitive_intervening_turn_clears_reference_not_saved_memories(setup):
    service, _, send = setup
    send("I like purple")
    send("What time is it?")
    assert "What should" in send("save that").json()["reply"]
    send("I like purple")
    send("My medical diagnosis changed")
    assert "What should" in send("remember it").json()["reply"]
    assert [m.text for m in store_for(service).list()] == ["I like purple"]


def test_context_references_do_not_cross_devices_conversations_or_restart(setup):
    service, _, send = setup
    send("I like purple")
    assert "What should" in send("remember it", token=TOKEN_B).json()["reply"]
    assert "What should" in send("remember it", context_id=conversation()).json()["reply"]
    app.state.memory = ChatMemory(service.directory, clock=service.clock)
    assert "What should" in send("remember it", history=[{"role": "user", "content": "I like purple"}]).json()["reply"]


def test_referential_permanent_save_requires_confirmation_and_can_be_cancelled(setup):
    service, _, send = setup
    send("I like purple")
    assert "Confirm permanent memory" in send("always remember it").json()["reply"]
    assert store_for(service).list()[0].level == 1
    send("Cancel")
    send("Confirm permanent memory")
    assert store_for(service).list()[0].level == 1
    send("always remember it")
    assert send("Confirm permanent memory").json()["reply"] == "Permanent memory saved."
    assert store_for(service).list()[0].level == 5


def test_preference_promotion_uses_existing_cross_day_rules_not_remember_word(setup):
    service, clock, send = setup
    send("I like purple")
    send("remember it")
    clock.value += timedelta(hours=23)
    new_context = conversation()
    send("I like purple", context_id=new_context)
    send("remember it", context_id=new_context)
    memory, = store_for(service).list()
    assert memory.level == 2 and memory.meaningful_recurrences == 2
    assert memory.expires_at == clock.value + timedelta(days=7)


@pytest.mark.parametrize("level", [4, 5])
def test_remembering_existing_preference_never_downgrades_protected_memory(setup, level):
    service, _, send = setup
    store_for(service).remember("I like purple", "preference", "seed", permanent=level == 5,
                               permanent_confirmed=level == 5)
    send("I like purple")
    send("remember it")
    assert store_for(service).list()[0].level == level


def test_retrieval_and_listing_keep_meaningful_preference_and_capability_context(setup, monkeypatch):
    _, _, send = setup
    send("I like purple")
    send("remember it")
    assert "I like purple" in send("What do you remember about me?").json()["reply"]
    captured = capture_provider(monkeypatch)
    send("What about purple?")
    assert "persistent, device-scoped memory" in captured[-1][0]["content"]
    facts = json.loads(captured[-1][1]["content"].split("\n", 1)[1])
    assert facts == [{"text": "I like purple"}]


def test_contextual_save_failure_never_claims_success(setup, monkeypatch):
    service, _, send = setup
    send("I like purple")
    def fail(*args, **kwargs):
        raise StorageBudgetExceeded("full")
    monkeypatch.setattr(store_for(service), "remember", fail)
    response = send("remember it")
    assert response.status_code == 503 and "No save" in response.json()["detail"]


@pytest.mark.parametrize("word", ["it", "that", "this", "those", "what I said"])
def test_storage_layer_rejects_unresolved_references(setup, word):
    from app.memory import MemoryCommands
    service, _, _ = setup
    store = store_for(service)
    with pytest.raises(ValueError, match="meaningful fact"):
        store.remember(word, "other", "test")
    with pytest.raises(ValueError, match="meaningful fact"):
        MemoryCommands(store).prepare("remember this: " + word, "test")
    assert store.list() == []


def test_color_correction_and_forgetting_do_not_restore_stale_references(setup):
    service, _, send = setup
    send("I like purple")
    assert "conflicts" in send("remember this: I dislike purple").json()["reply"]
    assert send("Actually, I don't like purple").json()["reply"] == "Memory corrected."
    memory, = store_for(service).list()
    assert memory.text == "I don't like purple" and memory.level == 1
    send("Forget purple")
    assert "What should" in send("remember it", history=[{"role": "user", "content": "I like purple"}]).json()["reply"]
    assert store_for(service).list() == []


@pytest.mark.parametrize("level", [0, 5, True, 1.0])
def test_initial_classification_cannot_bypass_permanent_confirmation(setup, level):
    from app.memory import MemoryCommands
    service, _, _ = setup
    store = store_for(service)
    with pytest.raises(ValueError, match="Initial memory level"):
        store.remember("I like purple", "preference", "test", initial_level=level)
    with pytest.raises(ValueError, match="Initial memory level"):
        MemoryCommands(store).prepare("remember this: I like purple", "test", initial_level=level)
    assert store.list() == []


def test_legacy_stateless_chat_and_no_anonymous_memory(setup):
    service, _, send = setup
    response = send("I like chess", token=None, context_id=None)
    assert response.status_code == 200 and response.json()["mode"] == "demo"
    assert not service.directory.exists()
    response = send("Remember this: I like chess", token=None, context_id=None)
    assert "identity" in response.json()["reply"]
    assert not service.directory.exists()


@pytest.mark.parametrize("token", ["", "short", "../" + "x" * 40, "x" * 44, "a b" * 20])
def test_invalid_identity_rejected_without_echo_or_storage(setup, token):
    service, _, send = setup
    response = send("Hello", token=token)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid device identity."}
    assert not service.directory.exists()


def test_authenticated_memory_requires_valid_conversation_and_no_user_id_override(setup):
    _, _, send = setup
    assert send("Hi", context_id=None).status_code == 422
    assert send("Hi", context_id="../../user-b").status_code == 422
    assert send("Hi", user_id="someone-else").status_code == 422


def test_clear_assertion_extracts_one_l1_memory_and_reinforces_existing_engine(setup):
    service, clock, send = setup
    response = send("I enjoy astronomy")
    assert response.status_code == 200 and response.json()["mode"] == "demo"
    store = store_for(service)
    memory = store.list()[0]
    assert memory.level == 1
    for _ in range(4):
        send("I like astronomy")
    assert len(store.list()) == 1
    assert store.get(memory.id).meaningful_recurrences == 1
    clock.value += timedelta(hours=23)
    send("I love astronomy")  # same conversation, another day
    assert store.get(memory.id).level == 1
    send("I enjoy astronomy", context_id=conversation())
    assert store.get(memory.id).level == 2


@pytest.mark.parametrize("text", ["Hello", "How are you?", "Do I like chess?", "My name is Alice",
    "My email is fake@example.com", "I take insulin", "My password is fake", "GROQ_API_KEY=fake",
    "I like medical treatments", "I like chess and my email is fake@example.com",
    "Someone said I like chess", "I like chess?", "I like my secret recovery code"])
def test_conservative_extraction_does_not_store_arbitrary_or_private_messages(setup, text):
    service, _, send = setup
    assert send(text).status_code == 200
    assert store_for(service).list() == []


def test_history_and_assistant_text_are_never_extracted(setup, monkeypatch):
    service, _, send = setup
    capture_provider(monkeypatch)

    async def assistant_fact(payload):
        return "I like chess."

    monkeypatch.setattr(provider, "complete", assistant_fact)
    response = send("Hi", history=[{"role": "user", "content": "I like astronomy"}])
    assert response.status_code == 200
    assert store_for(service).list() == []


def test_retrieval_is_relevant_bounded_and_has_no_internal_metadata(setup, monkeypatch):
    service, _, send = setup
    store = store_for(service)
    for i in range(5):
        store.remember(f"Chess project {i}", "project", f"seed-{i}")
    store.remember("I like gardening", "interest", "seed-garden")
    captured = capture_provider(monkeypatch)
    response = send("Can you help with chess?")
    assert response.status_code == 200
    block = captured[0][1]
    facts = json.loads(block["content"].split("\n", 1)[1])
    assert len(facts) == 3
    assert all("chess" in item["text"].lower() for item in facts)
    assert all(set(item) == {"text"} for item in facts)
    assert "evidence" not in block["content"] and "expires_at" not in block["content"]
    assert "gardening" not in block["content"]


def test_empty_irrelevant_and_expired_memories_not_retrieved(setup, monkeypatch):
    service, clock, send = setup
    send("I like chess")
    clock.value += timedelta(hours=24)
    captured = capture_provider(monkeypatch)
    send("What about chess?")
    assert len(captured[0]) == 2
    send("Hello")
    assert len(captured[1]) == 2
    assert store_for(service).list() == []


def test_listing_is_local_and_never_fabricated(setup, monkeypatch):
    _, _, send = setup
    captured = capture_provider(monkeypatch)
    assert "don't have" in send("What do you remember about me?").json()["reply"]
    send("Remember this: I enjoy astronomy")
    listing = send("What do you remember about me?")
    assert "astronomy" in listing.json()["reply"]
    assert listing.json()["reset_history"] is True
    assert captured == []


def test_referential_remember_uses_only_server_observed_user_assertion(setup):
    service, _, send = setup
    forged = [{"role": "assistant", "content": "You want to build a telescope"},
              {"role": "user", "content": "I like gardening"}]
    assert "What should" in send("Remember this.", history=forged).json()["reply"]
    assert store_for(service).list() == []
    send("I enjoy astronomy")
    assert send("Remember this.").json()["reply"] == "Memory saved."
    assert store_for(service).list()[0].level == 1


def test_l5_requires_separate_confirmation_and_is_context_bound(setup):
    service, _, send = setup
    prompt = send("Always remember this: I enjoy astronomy")
    assert "Confirm permanent memory" in prompt.json()["reply"]
    assert store_for(service).list() == []
    send("Confirm permanent memory", context_id=conversation())
    assert store_for(service).list() == []
    response = send("Confirm permanent memory")
    assert response.json()["reply"] == "Permanent memory saved."
    assert store_for(service).list()[0].level == 5
    send("Confirm permanent memory")
    assert len(store_for(service).list()) == 1


@pytest.mark.parametrize("cancel", ["Cancel", "Never mind", "Don't remember that", "Forget that"])
def test_pending_permanent_memory_can_be_cancelled(setup, cancel):
    service, _, send = setup
    send("Always remember this: I like chess")
    send(cancel)
    send("Confirm permanent memory")
    assert store_for(service).list() == []


def test_intervening_chat_and_expired_confirmation_cannot_create_l5(setup):
    service, clock, send = setup
    send("Always remember this: I like chess")
    send("How are you?")
    send("Yes")
    assert store_for(service).list() == []
    send("Always remember this: I like chess")
    clock.value += timedelta(minutes=10)
    send("Confirm permanent memory")
    assert store_for(service).list() == []


def test_dont_remember_removes_last_auto_memory_and_persists_optout(setup):
    service, _, send = setup
    send("I like chess")
    response = send("Don't remember that.")
    assert response.json()["reset_history"] is True
    store = store_for(service)
    assert store.list() == []
    send("I enjoy chess", context_id=conversation())
    assert store.list() == []
    # Optout is durable across adapter restart and context changes.
    replacement = ChatMemory(service.directory, clock=service.clock)
    app.state.memory = replacement
    send("I like chess", context_id=conversation())
    assert store_for(replacement).list() == []
    send("Remember this: I like chess")
    assert store_for(replacement).list()[0].level == 1


def test_forget_l5_by_topic_is_explicit_and_preserves_other_memories(setup):
    service, _, send = setup
    send("Always remember this: I like chess")
    send("Confirm permanent memory")
    send("Remember this: I like gardening")
    response = send("Forget chess")
    assert "forgotten" in response.json()["reply"]
    assert [m.text for m in store_for(service).list()] == ["I like gardening"]


def test_ambiguous_forget_requires_specific_target(setup):
    service, _, send = setup
    send("Remember this: Chess project one")
    send("Remember this: Chess project two")
    assert "Which memory" in send("Forget chess").json()["reply"]
    assert len(store_for(service).list()) == 2


def test_forgotten_context_is_not_replayed_from_client_history_or_after_restart(setup, monkeypatch):
    service, _, send = setup
    send("Remember this: I like chess")
    old = [{"role": "user", "content": "I like chess"}, {"role": "assistant", "content": "You enjoy chess"}]
    send("Forget chess")
    captured = capture_provider(monkeypatch)
    send("What hobby do I like?", history=old)
    assert all("chess" not in item["content"].lower() for item in captured[-1])
    app.state.memory = ChatMemory(service.directory, clock=service.clock)
    send("What hobby do I like?", context_id=conversation(), history=old)
    assert all("chess" not in item["content"].lower() for item in captured[-1])


def test_history_after_forget_accepts_only_new_server_seen_turns(setup, monkeypatch):
    _, _, send = setup
    send("I like chess")
    send("Forget chess")
    captured = capture_provider(monkeypatch)
    send("Hello again")
    send("How are you?", history=[{"role": "user", "content": "Hello again"},
                                  {"role": "user", "content": "I like chess"}])
    assert any(item["content"] == "Hello again" for item in captured[-1])
    assert all(item["content"] != "I like chess" for item in captured[-1])


def test_explicit_correction_preserves_l5_and_invalidates_old_context(setup):
    service, _, send = setup
    send("Always remember this: I like chess")
    send("Confirm permanent memory")
    response = send("Correct chess: I dislike chess")
    assert response.json()["reply"] == "Memory corrected."
    memory = store_for(service).list()[0]
    assert memory.level == 5 and memory.text == "I dislike chess"
    assert memory.revision == 2


def test_natural_correction_and_preference_fact_key_reused(setup):
    service, _, send = setup
    send("Remember this: I prefer concise answers")
    send("Actually, I prefer detailed explanations")
    memory = store_for(service).list()[0]
    assert memory.text == "I prefer detailed explanations" and memory.level == 1
    assert memory.fact_key == "response-style"


def test_natural_negative_interest_correction(setup):
    service, _, send = setup
    send("Remember this: I like chess")
    assert send("Actually, I don't like chess").json()["reply"] == "Memory corrected."
    assert store_for(service).list()[0].text == "I don't like chess"


def test_project_discontinuation_does_not_change_l4_importance(setup):
    service, _, send = setup
    send("Remember this: I'm working on B7")
    response = send("I gave up B7")
    assert response.json()["reply"] == "Project status updated."
    memory = store_for(service).list()[0]
    assert memory.activity == "discontinued" and memory.level == 4
    send("I'm working on B7")
    assert store_for(service).get(memory.id).activity == "discontinued"


def test_device_isolation_listing_retrieval_deletion_and_confirmation(setup, monkeypatch):
    service, _, send = setup
    send("Remember this: I like chess", token=TOKEN_A)
    assert "don't have" in send("What do you remember about me?", token=TOKEN_B).json()["reply"]
    captured = capture_provider(monkeypatch)
    send("Any chess advice?", token=TOKEN_B)
    assert len(captured[0]) == 2
    send("Forget 1", token=TOKEN_B)
    assert len(store_for(service, TOKEN_A).list()) == 1
    send("Always remember this: I like gardening", token=TOKEN_A)
    send("Confirm permanent memory", token=TOKEN_B)
    assert store_for(service, TOKEN_B).list() == []
    assert len(store_for(service, TOKEN_A).list()) == 1


def test_identity_never_sent_to_model_or_saved_in_memory_files(setup, monkeypatch):
    service, _, send = setup
    captured = capture_provider(monkeypatch)
    send("I like chess", history=[{"role": "user", "content": TOKEN_A}])
    assert TOKEN_A not in json.dumps(captured)
    response = send("Remember this: " + TOKEN_A)
    assert "can't save" in response.json()["reply"]
    for file in service.directory.rglob("*"):
        if file.is_file():
            assert TOKEN_A.encode() not in file.read_bytes()


@pytest.mark.parametrize("text", ["Remember this: My email is fake@example.com",
    "Always remember this: My password is fake", "Remember this: My medical diagnosis changed"])
def test_explicit_commands_do_not_bypass_chat_privacy_guard(setup, text):
    service, _, send = setup
    response = send(text)
    assert "can't save" in response.json()["reply"]
    send("Confirm permanent memory")
    assert store_for(service).list() == []


def test_memory_not_extracted_when_provider_fails(setup, monkeypatch):
    service, _, send = setup
    monkeypatch.setenv("GROQ_API_KEY", "backend-test-key")

    async def unavailable(payload):
        raise provider.ProviderUnavailable()

    monkeypatch.setattr(provider, "complete", unavailable)
    assert send("I like chess").status_code == 502
    assert store_for(service).list() == []


def test_failed_save_does_not_claim_success_or_delete_protected_memories(setup, monkeypatch):
    service, _, send = setup
    send("Remember this: I like chess")
    store = store_for(service)

    def fail(*args, **kwargs):
        raise StorageBudgetExceeded("full")

    monkeypatch.setattr(store, "observe", fail)
    capture_provider(monkeypatch)

    async def hallucinated_receipt(payload):
        return json.dumps({"reply": "I've saved that to memory.", "decisions": {"proposals": [{
            "action": "SAVE", "fact": "I like gardening", "category": "interest",
            "evidence": [{"message_id": "current", "start": 0, "end": 16}],
            "record": None, "requires_clarification": False}]}})

    monkeypatch.setattr(provider, "complete", hallucinated_receipt)
    response = send("I like gardening")
    assert "I've saved" not in response.json()["reply"]
    assert "couldn't save" in response.json()["reply"]
    assert [m.text for m in store.list()] == ["I like chess"]


def test_explicit_storage_failure_has_no_success_receipt(setup, monkeypatch):
    service, _, send = setup
    store = store_for(service)

    def fail(*args, **kwargs):
        raise StorageBudgetExceeded("full")

    monkeypatch.setattr(store, "remember", fail)
    response = send("Remember this: I like chess")
    assert response.status_code == 503
    assert response.json()["detail"] == "Memory is unavailable. No save or deletion is confirmed."
    assert store.list() == []


def test_inflight_reply_cannot_resurrect_forgotten_data(setup):
    service, _, send = setup
    send("I like chess")
    plan = service.prepare(TOKEN_A, conversation(), "I like chess", [])
    send("Forget chess")
    reply, reset = service.finish(plan, "I like chess", "You like chess")
    assert reset is True and "chess" not in reply
    assert store_for(service).list() == []


def test_reset_requires_confirmation_and_does_not_touch_other_device(setup):
    service, _, send = setup
    send("Remember this: I like chess")
    send("Remember this: I like gardening", token=TOKEN_B)
    send("Forget everything")
    assert len(store_for(service).list()) == 1
    send("Confirm")
    assert store_for(service).list() == []
    assert len(store_for(service, TOKEN_B).list()) == 1


def test_budget_is_shared_across_device_directories(tmp_path):
    service = ChatMemory(tmp_path / "shared", budget_bytes=524288)
    with service._scope():
        a, _ = service._store(service.owner(TOKEN_A))
        b, _ = service._store(service.owner(TOKEN_B))
        assert a.budget_directory == b.budget_directory == service.directory
        a.remember("Protected chess project", "project", "user", permanent=True, permanent_confirmed=True)
        failed = False
        for index in range(30):
            try:
                b.remember(f"Project {index}: " + "x" * 6000, "project", "user")
            except StorageBudgetExceeded:
                failed = True
                break
        assert failed and a.list()[0].level == 5
        assert a.storage_bytes() <= service.budget_bytes


def test_concurrent_devices_have_no_cross_user_state(setup):
    service, _, _ = setup

    def write(pair):
        token, text = pair
        plan = service.prepare(token, conversation(), "Remember this: " + text, [])
        assert plan.reply == "Memory saved."

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(write, [(TOKEN_A, "I like chess"), (TOKEN_B, "I like gardening")]))
    assert [m.text for m in store_for(service, TOKEN_A).list()] == ["I like chess"]
    assert [m.text for m in store_for(service, TOKEN_B).list()] == ["I like gardening"]


def test_sensitive_chat_still_works_without_creating_an_ambiguous_forget_target(setup, monkeypatch):
    service, _, send = setup
    send("Remember this: I like chess")
    captured = capture_provider(monkeypatch)
    response = send("I like chess and my password is fake-value")
    assert response.json()["reply"] == "Here is some advice."
    assert len(captured) == 1
    assert "Which memory" in send("Forget that").json()["reply"]
    assert len(store_for(service).list()) == 1


def test_forgotten_project_remains_opted_out_across_contractions(setup):
    service, _, send = setup
    send("I'm working on B7")
    send("Don't remember that")
    send("I am working on B7", context_id=conversation())
    assert store_for(service).list() == []


def test_explicit_negative_interest_does_not_bypass_duplicate_conflict_detection(setup):
    service, _, send = setup
    send("Remember this: I like chess")
    response = send("Remember this: I dislike chess")
    assert "conflicts" in response.json()["reply"]
    assert [m.text for m in store_for(service).list()] == ["I like chess"]


def test_unresolved_intervening_command_cancels_old_permanent_proposal(setup):
    service, _, send = setup
    send("Always remember this: I like chess")
    send("Correct an unknown topic: I like gardening")
    send("Yes")
    assert store_for(service).list() == []
