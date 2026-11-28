from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from app.memory import MemoryCommands, MemoryConflict, MemoryStore, PrivacyError, StorageBudgetExceeded
from app.memory.policy import MAX_STORAGE_BYTES


class Clock:
    def __init__(self):
        self.value = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value += timedelta(**kwargs)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return MemoryStore(tmp_path / "memory", clock=clock)


def observe(store, text="I enjoy astronomy", context="chat-one", category="interest", **kwargs):
    return store.observe(text, category, context, sensitivity="non_sensitive", **kwargs)


def established(store, clock, *, feedback=False):
    memory = observe(store)
    start = clock.value
    # Second independent conversation before the initial 24-hour TTL expires.
    clock.advance(hours=23)
    memory = observe(store, context="chat-two")
    assert memory.level == 2
    for day in (3, 5, 8, 11, 15):
        clock.value = start + timedelta(days=day)
        memory = observe(store, context=f"chat-day-{day}")
    assert memory.level == 3
    if feedback:
        store.feedback(memory.id, True, "feedback-session")
    return memory, start


def test_record_fields_persistence_and_export_schema(store, clock):
    memory = observe(store)
    assert memory.level == 1 and memory.activity == "unknown"
    assert memory.expires_at == clock.value + timedelta(hours=24)
    assert memory.created_at == memory.updated_at == memory.last_seen_at == clock.value
    assert memory.revision == 1
    assert memory.meaningful_recurrences == 1
    assert memory.evidence[0].kind == "mention"
    reopened = MemoryStore(store.directory, clock=clock)
    assert reopened.get(memory.id) == memory
    payload = json.loads(store.export_json())
    assert payload["schema_version"] == 1
    assert payload["memories"][0]["evidence"][0]["context_id"] == "chat-one"


def test_exact_and_confident_semantic_duplicates_merge(store):
    first = observe(store)
    for text in (" I ENJOY   astronomy. ", "I like astronomy", "I love astronomy", "I am interested in astronomy"):
        assert observe(store, text, context="chat-two").id == first.id
    assert len(store.list()) == 1
    assert store.get(first.id).meaningful_recurrences == 1


def test_semantic_matching_does_not_guess_between_similar_topics(store):
    a = observe(store, "I like astronomy")
    b = observe(store, "I like astrology")
    c = observe(store, "I like astronomy and astrology")
    assert len({a.id, b.id, c.id}) == 3
    # Different categories are separate knowledge, not silently collapsed.
    d = observe(store, "I like astronomy", category="preference")
    assert d.id != a.id


def test_repetition_same_context_or_day_cannot_promote(store, clock):
    memory = observe(store)
    for index in range(20):
        observe(store, context=f"same-day-{index}")
    for _ in range(20):
        observe(store)
    assert store.get(memory.id).level == 1
    assert store.get(memory.id).meaningful_recurrences == 1
    # The same conversation continued next day is still not independent evidence.
    clock.advance(hours=23)
    assert observe(store).meaningful_recurrences == 1
    # A conversation already seen the first day cannot be repackaged as a new context.
    assert observe(store, context="same-day-0").level == 1
    assert observe(store, context="genuinely-new").level == 2


def test_midnight_boundary_alone_is_not_meaningful_promotion(store, clock):
    clock.value = clock.value.replace(hour=23, minute=59)
    memory = observe(store)
    clock.advance(minutes=2)
    memory = observe(store, context="new-chat")
    assert memory.meaningful_recurrences == 2
    assert memory.level == 1


def test_l1_expiration_boundary_and_cascading_cleanup(store, clock):
    memory = observe(store)
    clock.advance(hours=24)
    assert store.get(memory.id) is None
    assert store.list() == []
    assert json.loads(store.export_json())["memories"] == []
    assert store.expire() == [memory.id]
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT count(*) FROM evidence").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM aliases").fetchone()[0] == 0


def test_l1_inactivity_refresh_does_not_increase_recurrence(store, clock):
    memory = observe(store)
    clock.advance(hours=20)
    refreshed = observe(store)
    assert refreshed.expires_at == clock.value + timedelta(hours=24)
    assert refreshed.meaningful_recurrences == 1
    clock.advance(hours=10)
    assert store.get(memory.id) is not None


def test_l2_has_seven_day_retention(store, clock):
    memory = observe(store)
    clock.advance(hours=23)
    memory = observe(store, context="chat-two")
    assert memory.level == 2
    assert memory.expires_at == clock.value + timedelta(days=7)
    clock.advance(days=7)
    assert store.get(memory.id) is None
    assert store.expire() == [memory.id]


def test_l3_requires_spread_and_expires_after_90_days_inactivity(store, clock):
    memory, _ = established(store, clock)
    assert memory.meaningful_recurrences == 7
    assert memory.expires_at == clock.value + timedelta(days=90)
    clock.advance(days=89)
    memory = observe(store, context="returning-later")
    assert memory.level == 3
    assert memory.expires_at == clock.value + timedelta(days=90)
    clock.advance(days=90)
    assert store.get(memory.id) is None
    assert memory.id in store.expire()


def test_many_days_compressed_cannot_early_promote_l3(store, clock):
    memory = observe(store)
    for index in range(1, 8):
        clock.advance(hours=23)
        memory = observe(store, context=f"daily-chat-{index}")
    assert memory.meaningful_recurrences == 8
    assert memory.level == 2


@pytest.mark.parametrize("feedback,expected", [(None, 3), (False, 3), (True, 4)])
def test_l4_conservative_feedback_gate_and_never_automatic_l5(store, clock, feedback, expected):
    memory, start = established(store, clock)
    if feedback is not None:
        store.feedback(memory.id, feedback, "feedback-session")
    for day in range(20, 81, 5):
        clock.value = start + timedelta(days=day)
        memory = observe(store, context=f"long-term-{day}")
    assert memory.level == expected
    assert memory.level != 5
    if expected == 4:
        assert memory.expires_at is None
        clock.advance(days=1000)
        assert store.get(memory.id).level == 4


def test_negative_feedback_overrides_older_positive_feedback(store, clock):
    memory, start = established(store, clock, feedback=True)
    store.feedback(memory.id, False, "negative-feedback")
    for day in range(20, 76, 5):
        clock.value = start + timedelta(days=day)
        memory = observe(store, context=f"later-{day}")
    assert memory.level == 3


def test_feedback_itself_is_not_a_recurrence(store, clock):
    memory = observe(store)
    clock.advance(hours=20)
    for i in range(20):
        memory = store.feedback(memory.id, True, f"feedback-{i}")
    assert memory.level == 1
    assert memory.meaningful_recurrences == 1


def test_explicit_remember_l4_and_l5_confirmation_protection(store, clock):
    memory = store.remember("I enjoy astronomy", "interest", "explicit-chat")
    assert memory.level == 4 and memory.expires_at is None
    with pytest.raises(ValueError):
        store.remember("I enjoy astronomy", "interest", "explicit-chat", permanent=True)
    permanent = store.remember("I enjoy astronomy", "interest", "explicit-chat", permanent=True, permanent_confirmed=True)
    assert permanent.level == 5
    assert any(e.details.get("permanent_confirmation") for e in permanent.evidence)
    clock.advance(days=1000)
    assert store.expire() == []
    assert observe(store, context="future-chat").level == 5
    assert store.remember("I enjoy astronomy", "interest", "remember-again").level == 5
    assert store.set_activity(permanent.id, "discontinued", "status-change").level == 5


@pytest.mark.parametrize("state", ["active", "paused", "discontinued", "unknown"])
def test_activity_independent_of_importance(store, state):
    memory = store.remember("Build a telescope", "project", "project-chat")
    result = store.set_activity(memory.id, state, "status-chat")
    assert result.activity == state and result.level == memory.level
    assert result.evidence[-1].details["to"] == state
    assert store.get(memory.id).activity == state


def test_remention_does_not_restart_cancelled_project_or_imply_dislike(store, clock):
    memory = observe(store, "Build a telescope", category="project")
    store.set_activity(memory.id, "discontinued", "quit-chat")
    clock.advance(hours=23)
    again = observe(store, "Build a telescope", category="project", context="later-chat")
    assert again.activity == "discontinued"
    assert again.level == 1
    assert "dislike" not in again.text


def test_negation_is_a_conflict_and_never_silently_replaces(store):
    memory = observe(store, "I like astronomy")
    with pytest.raises(MemoryConflict):
        observe(store, "I don't like astronomy", context="different-chat")
    assert store.get(memory.id) == memory
    fixed = store.correct(memory.id, "I don't like astronomy", "correction-chat")
    assert fixed.id == memory.id and fixed.revision == 2
    assert fixed.meaningful_recurrences == 1
    assert fixed.evidence[-1].details["previous_text"] == memory.text
    assert observe(store, "I dislike astronomy", context="post-correction").id == memory.id


def test_fact_key_contradictions_and_correction_preserve_l5(store):
    memory = store.remember("My editor is Vim", "preference", "first", fact_key="preferred-editor",
                            permanent=True, permanent_confirmed=True)
    with pytest.raises(MemoryConflict):
        observe(store, "My editor is VS Code", category="preference", context="second", fact_key="preferred-editor")
    changed = store.correct(memory.id, "My editor is VS Code", "correct-editor")
    assert changed.level == 5 and changed.expires_at is None
    assert changed.fact_key == "preferred-editor"
    assert changed.created_at == memory.created_at
    assert changed.meaningful_recurrences == 1


def test_correction_does_not_overwrite_another_memory(store):
    a = observe(store, "Build a telescope", category="project")
    b = observe(store, "Build a radio", category="project")
    with pytest.raises(MemoryConflict):
        store.correct(a.id, b.text, "correction")
    assert store.get(a.id) == a
    assert store.get(b.id) == b


def test_explicit_verified_equivalence_merge_keeps_l5_and_history(store, clock):
    a = store.remember("Build a telescope", "project", "first", permanent=True, permanent_confirmed=True)
    clock.advance(hours=23)
    b = observe(store, "Construct an optical telescope", category="project", context="second")
    with pytest.raises(ValueError):
        store.merge(a.id, b.id, confirmed_equivalent=False, context_id="merge-chat")
    merged = store.merge(a.id, b.id, confirmed_equivalent=True, context_id="merge-chat")
    assert merged.id == b.id and merged.level == 5
    assert merged.created_at == a.created_at
    assert merged.meaningful_recurrences == 2
    assert store.get(a.id) is None
    assert observe(store, a.text, category="project", context="third").id == b.id
    assert any(e.kind == "merge" for e in merged.evidence)


def test_merge_does_not_double_count_same_day_or_conversation(store):
    a = observe(store, "Build a telescope", category="project")
    b = observe(store, "Construct an optical telescope", category="project")
    merged = store.merge(a.id, b.id, confirmed_equivalent=True, context_id="merge-chat")
    assert merged.meaningful_recurrences == 1


def test_merge_preserves_all_confident_semantic_identities(store):
    a = observe(store, "I like astronomy")
    b = observe(store, "Astronomy is an enjoyable hobby")
    merged = store.merge(a.id, b.id, confirmed_equivalent=True, context_id="merge-chat")
    assert observe(store, "I enjoy astronomy", context="new-chat").id == merged.id
    with pytest.raises(MemoryConflict):
        observe(store, "I dislike astronomy", context="new-chat")
    store.correct(merged.id, "I dislike astronomy", "correction")
    assert observe(store, "I don't like astronomy", context="another-chat").id == merged.id


def test_correction_reclaims_expired_conflicting_alias(store, clock):
    temporary = observe(store, "I like astronomy")
    permanent = store.remember("Astronomy is a hobby", "interest", "explicit")
    clock.advance(hours=24)
    corrected = store.correct(permanent.id, temporary.text, "correction")
    assert corrected.id == permanent.id
    assert store.get(temporary.id) is None


def test_expired_memory_reappears_as_new_temporary_memory(store, clock):
    memory = observe(store)
    clock.advance(days=2)
    new = observe(store, context="later")
    assert new.id != memory.id
    assert new.level == 1 and new.meaningful_recurrences == 1
    assert store.get(memory.id) is None


def test_individual_delete_cascades_and_allows_explicit_l5_forget(store):
    memory = store.remember("Build a telescope", "project", "explicit", permanent=True, permanent_confirmed=True)
    assert store.delete(memory.id) is True
    assert store.delete(memory.id) is False
    assert store.get(memory.id) is None
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT count(*) FROM evidence").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM aliases").fetchone()[0] == 0


def test_complete_reset_removes_l5_evidence_and_owned_exports_but_not_other_files(store):
    observe(store)
    store.remember("Build a telescope", "project", "explicit", permanent=True, permanent_confirmed=True)
    export = store.export_file()
    foreign = store.directory / "unrelated.bin"
    foreign.write_bytes(b"not memory")
    assert store.reset() == 2
    assert not export.exists() and foreign.exists()
    assert store.list() == []
    with sqlite3.connect(store.path) as db:
        for table in ("memories", "evidence", "aliases", "identities", "exports"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("text", [
    "My API key is fake-value", "My password is fake-value", "My username is test-user",
    "gsk_" + "x" * 40, "sk-" + "x" * 30, "Bearer fake-value", "My recovery code is fake-value",
    "https://example:fake-value@example.com",
    "GROQ_API_KEY=fake-value", "database_password=fake-value", "api\nkey: fake-value",
    "client    secret: fake-value", "My PIN is 1234", "My token is fake-value",
])
def test_credentials_never_stored_even_when_explicitly_confirmed(store, text):
    for function in (
        lambda: observe(store, text),
        lambda: store.remember(text, "other", "explicit", confirm_sensitive=True),
    ):
        with pytest.raises(PrivacyError):
            function()
    assert store.list() == []


@pytest.mark.parametrize("text", ["My email is test@example.com", "My phone is 214-555-0123",
    "I am allergic to peanuts", "My medical diagnosis changed", "My religion is private",
    "I live at 123 Main Street", "My salary is private"])
def test_sensitive_information_requires_explicit_confirmation(store, text):
    with pytest.raises(PrivacyError):
        observe(store, text)
    with pytest.raises(PrivacyError):
        store.remember(text, "other", "explicit")
    assert store.list() == []
    accepted = store.remember(text, "other", "explicit", confirm_sensitive=True)
    assert accepted.text == text


def test_unknown_sensitivity_and_automatic_facts_are_fail_closed(store):
    with pytest.raises(PrivacyError):
        store.observe("I enjoy astronomy", "interest", "chat-one")
    with pytest.raises(PrivacyError):
        observe(store, "A personal fact", category="fact")
    with pytest.raises(ValueError):
        store.remember("Some medical information", "other", "explicit", confirm_sensitive="false")
    assert store.list() == []


@pytest.mark.parametrize("category", ["interest", "fact"])
@pytest.mark.parametrize("sensitivity", ["unknown", "sensitive"])
@pytest.mark.parametrize("classified_fact", [False, True])
def test_classified_fact_gate_never_overrides_unknown_or_sensitive_data(
        store, category, sensitivity, classified_fact):
    from app.memory.policy import check_text
    text = "I use FreeCAD for mechanical design"
    with pytest.raises(PrivacyError):
        check_text(text, category, automatic=True, sensitivity=sensitivity,
                   classified_fact=classified_fact)
    with pytest.raises(PrivacyError):
        store.observe(text, category, "chat-one", sensitivity=sensitivity,
                      classified_fact=classified_fact)
    assert store.list() == []


def test_generic_fact_needs_both_classification_and_non_sensitive_attestation(store):
    text = "I use FreeCAD for mechanical design"
    with pytest.raises(PrivacyError):
        store.observe(text, "fact", "chat-one", sensitivity="non_sensitive")
    saved = store.observe(text, "fact", "chat-one", sensitivity="non_sensitive",
                          classified_fact=True, promotion_ceiling=3)
    assert store.get(saved.id).text == text and saved.level == 1
    with pytest.raises(PrivacyError):
        store.observe("My medical diagnosis is private", "fact", "chat-two",
                      sensitivity="non_sensitive", classified_fact=True)
    assert len(store.list()) == 1


def test_secrets_cannot_enter_via_correction_or_context_metadata(store):
    memory = observe(store)
    with pytest.raises(PrivacyError):
        store.correct(memory.id, "password: fake-value", "correct", confirm_sensitive=True)
    with pytest.raises(PrivacyError):
        observe(store, context="gsk_" + "x" * 40)
    with pytest.raises(PrivacyError):
        observe(store, fact_key="api-key")
    assert store.get(memory.id) == memory


def test_storage_limit_atomic_rollback_and_no_l5_eviction(tmp_path, clock):
    store = MemoryStore(tmp_path / "small", budget_bytes=524288, clock=clock)
    protected = store.remember("Build a telescope", "project", "explicit", permanent=True, permanent_confirmed=True)
    failure_seen = False
    for index in range(100):
        before = store.export_json()
        try:
            store.remember(f"Project {index}: " + "x" * 6000, "project", f"project-{index}")
        except StorageBudgetExceeded:
            failure_seen = True
            assert store.export_json() == before
            break
    assert failure_seen
    assert store.storage_bytes() <= store.budget_bytes
    assert store.get(protected.id).level == 5
    count = len(store.list())
    assert store.delete(protected.id)
    assert len(store.list()) == count - 1


def test_shared_budget_includes_other_files_and_export_refuses_without_damage(tmp_path, clock):
    store = MemoryStore(tmp_path / "shared", budget_bytes=524288, clock=clock)
    memory = observe(store)
    with sqlite3.connect(store.path) as db:
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
    spare = store.budget_bytes - pages * (3 * page_size + 16) - 16384
    external = store.directory / "other-component.bin"
    external.write_bytes(b"x" * max(0, spare - 100))
    with pytest.raises(StorageBudgetExceeded):
        store.export_file()
    assert not (store.directory / "memory-export.json").exists()
    assert store.get(memory.id) == memory
    assert store.storage_bytes() <= store.budget_bytes


def test_read_export_available_if_out_of_band_files_fill_directory(tmp_path, clock):
    store = MemoryStore(tmp_path / "externally-full", budget_bytes=524288, clock=clock)
    memory = observe(store)
    # Exercise the same cap policy at a small size without allocating a GB.
    with (store.directory / "external.bin").open("wb") as file:
        file.truncate(store.budget_bytes)
    with pytest.raises(StorageBudgetExceeded):
        observe(store, "I like chess")
    assert json.loads(store.export_json())["memories"][0]["id"] == memory.id


def test_budget_validation_and_shared_policy(tmp_path, clock):
    for size in (MAX_STORAGE_BYTES + 1, 1000, True, 1.5):
        with pytest.raises(ValueError):
            MemoryStore(tmp_path / "invalid", budget_bytes=size, clock=clock)
    store = MemoryStore(tmp_path / "shared", budget_bytes=524288, clock=clock)
    with pytest.raises(ValueError):
        MemoryStore(store.directory, budget_bytes=1048576, clock=clock)


def test_export_failure_removes_partial_snapshot_and_preserves_memory(store, monkeypatch):
    observe(store)
    before = store.export_json()
    original = store._other_bytes
    calls = 0

    def changed_usage():
        nonlocal calls
        calls += 1
        # Simulate another component consuming the remaining reservation just before commit.
        return store.budget_bytes if calls >= 3 else original()

    monkeypatch.setattr(store, "_other_bytes", changed_usage)
    with pytest.raises(StorageBudgetExceeded):
        store.export_file()
    assert not (store.directory / "memory-export.json").exists()
    assert store.export_json() == before
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT count(*) FROM exports").fetchone()[0] == 0


def test_export_filename_cannot_contain_credentials(store):
    with pytest.raises(PrivacyError):
        store.export_file("gsk_" + "x" * 40 + ".json")


def test_missing_or_invalid_ids_do_not_touch_existing_data(store):
    memory = observe(store)
    for invalid in (True, False, 0, -1, "1"):
        with pytest.raises(ValueError):
            store.delete(invalid)
    assert store.get(999999) is None
    with pytest.raises(KeyError):
        store.correct(999999, "I like chess", "correction")
    assert store.get(memory.id) == memory


def test_export_roundtrip_and_no_overwrite_or_path_escape(store):
    memory = store.remember("I enjoy astronomy", "interest", "explicit")
    path = store.export_file("snapshot.json")
    assert json.loads(path.read_text(encoding="utf-8"))["memories"][0]["id"] == memory.id
    with pytest.raises(FileExistsError):
        store.export_file("snapshot.json")
    for name in ("../escaped.json", "memory.sqlite3", "/escaped.json"):
        with pytest.raises(ValueError):
            store.export_file(name)


def test_concurrent_writers_merge_one_memory_and_one_recurrence(store, clock):
    other = MemoryStore(store.directory, clock=clock)
    with ThreadPoolExecutor(max_workers=4) as pool:
        memories = list(pool.map(lambda i: observe(store if i % 2 else other, context=f"thread-{i}"), range(12)))
    assert len({m.id for m in memories}) == 1
    assert store.list()[0].meaningful_recurrences == 1


def test_invalid_values_and_naive_clock(store, tmp_path):
    with pytest.raises(ValueError):
        observe(store, " ")
    with pytest.raises(ValueError):
        observe(store, "x" * 8001)
    with pytest.raises(ValueError):
        observe(store, context="not an opaque context")
    memory = observe(store)
    with pytest.raises(ValueError):
        store.set_activity(memory.id, "hated", "status")
    naive = MemoryStore(tmp_path / "naive", clock=lambda: datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        observe(naive)


def test_backward_clock_cannot_extend_or_shrink_evidence(store, clock):
    memory = observe(store)
    clock.advance(hours=-1)
    with pytest.raises(ValueError):
        observe(store, context="backward")
    clock.advance(hours=1)
    assert store.get(memory.id) == memory


def test_commands_are_staged_cancellable_context_bound_and_one_shot(store, clock):
    commands = MemoryCommands(store)
    pending = commands.prepare("always remember this: Build a telescope", "user-chat", category="project")
    assert store.list() == []
    with pytest.raises(ValueError):
        commands.confirm(pending.id, "other-chat")
    memory = commands.confirm(pending.id, "user-chat")
    assert memory.level == 5
    with pytest.raises(KeyError):
        commands.confirm(pending.id, "user-chat")
    forgotten = commands.prepare(f"forget {memory.id}", "user-chat")
    assert commands.cancel(forgotten.id, "user-chat")
    assert store.get(memory.id) is not None
    with pytest.raises(KeyError):
        commands.confirm(forgotten.id, "user-chat")
    correction = commands.prepare(f"correct {memory.id}: Build a radio telescope", "user-chat")
    assert commands.confirm(correction.id, "user-chat").text == "Build a radio telescope"
    assert store.get(memory.id).level == 5
    command = commands.prepare(f"cancel project {memory.id}", "user-chat")
    assert commands.confirm(command.id, "user-chat").activity == "discontinued"
    reset = commands.prepare("reset memory", "user-chat")
    assert commands.confirm(reset.id, "user-chat") == 1
    assert store.list() == []


@pytest.mark.parametrize("verb,state", [("pause", "paused"), ("resume", "active"), ("discontinue", "discontinued")])
def test_activity_commands_preserve_memory_level(store, verb, state):
    memory = store.remember("Build a telescope", "project", "explicit")
    commands = MemoryCommands(store)
    pending = commands.prepare(f"{verb} {memory.id}", "command-chat")
    result = commands.confirm(pending.id, "command-chat")
    assert result.level == 4 and result.activity == state


def test_confirmed_forget_command_deletes_only_target(store):
    a = store.remember("Build a telescope", "project", "explicit")
    b = store.remember("Build a radio", "project", "explicit")
    commands = MemoryCommands(store)
    pending = commands.prepare(f"forget {a.id}", "command-chat")
    assert commands.confirm(pending.id, "command-chat") is True
    assert store.get(a.id) is None and store.get(b.id) == b


def test_cancel_text_only_cancels_current_context_and_stale_commands_expire(store, clock):
    commands = MemoryCommands(store)
    a = commands.prepare("remember this: Build a telescope", "chat-a", category="project")
    b = commands.prepare("remember this: Build a radio", "chat-b", category="project")
    assert commands.prepare("cancel", "chat-a") is None
    with pytest.raises(KeyError):
        commands.confirm(a.id, "chat-a")
    assert commands.confirm(b.id, "chat-b").level == 4
    pending = commands.prepare("reset memory", "chat-a")
    clock.advance(minutes=10)
    with pytest.raises(KeyError):
        commands.confirm(pending.id, "chat-a")
    assert len(store.list()) == 1


def test_commands_cannot_stage_credentials_and_sensitive_data_without_consent(store):
    commands = MemoryCommands(store)
    with pytest.raises(PrivacyError):
        commands.prepare("always remember this: password: fake-value", "chat-a", confirm_sensitive=True)
    with pytest.raises(PrivacyError):
        commands.prepare("remember this: My email is test@example.com", "chat-a")
    assert store.list() == []


def test_pending_command_ram_is_bounded(store):
    commands = MemoryCommands(store)
    for i in range(32):
        commands.prepare(f"remember this: Project {i}", "chat-a", category="project")
    with pytest.raises(ValueError):
        commands.prepare("remember this: Another project", "chat-a", category="project")
    commands.prepare("cancel", "chat-a")
    assert commands.prepare("remember this: Another project", "chat-a", category="project")
