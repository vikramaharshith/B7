from datetime import datetime, timedelta, timezone
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient

from app import provider
from app.main import app
from app.chat_memory import ChatMemory
from app.settings_model import DeviceSettings

A, B = "a" * 43, "b" * 43


@pytest.fixture
def env(tmp_path, monkeypatch):
    now = [datetime(2026, 1, 1, 12, tzinfo=timezone.utc)]
    service = ChatMemory(tmp_path / "data", clock=lambda: now[0])
    monkeypatch.setitem(app.state._state, "memory", service)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("B7_ALLOW_INSECURE_MEMORY_HTTP", raising=False)
    client = TestClient(app, base_url="https://testserver")
    headers = {"Authorization": "Bearer " + A}
    assert client.post("/device/register", headers=headers).status_code == 200
    assert client.post("/device/register", headers={"Authorization": "Bearer " + B}).status_code == 200
    return service, client, headers, now


def store(service, token=A):
    with service._scope():
        return service._store(service.owner(token))[0]


def test_read_only_refresh_sequence_never_deletes_or_revises_records(env):
    service, client, headers, _ = env
    own = store(service)
    for level in (1, 4, 5):
        memory = own.remember(f"I use design tool number {level}", "fact", f"seed-{level}",
                              permanent=level == 5, permanent_confirmed=level == 5)
        if level == 1:
            own.set_level(memory.id, 1, "seed-level")
    before = own.list()
    # Actual Android ManagementState.refresh: register, search, storage. Also
    # exercise filters/pagination and export; no delete endpoint is invoked.
    for level in (None, 1, 2, 3, 4, 5, None):
        assert client.post("/device/register", headers=headers).status_code == 200
        body = {"offset": 0, "limit": 25}
        if level is not None:
            body["level"] = level
        assert client.post("/memory/search", headers=headers, json=body).status_code == 200
        assert client.get("/memory/storage", headers=headers).status_code == 200
        assert own.list() == before
    assert client.get("/memory/export", headers=headers).status_code == 200
    assert own.list() == before


def seed(service, token=A, text="I enjoy astronomy", level=4):
    s = store(service, token)
    m = s.remember(text, "interest", "seed", permanent=level == 5, permanent_confirmed=level == 5)
    if level < 4:
        m = s.set_level(m.id, level, "seed-level")
    return m


@pytest.mark.parametrize("path", ["/memory/1", "/memory/storage", "/memory/export", "/settings"])
def test_private_routes_require_secret_bearer_not_device_id(env, path):
    _, client, _, _ = env
    for headers in ({}, {"X-B7-Device-Token": A}, {"Authorization": "Bearer public-device-id"}, {"Authorization": "Bearer " + "c" * 43}):
        response = client.get(path, headers=headers)
        assert response.status_code == 401
        assert A not in response.text
        assert response.headers["Cache-Control"] == "no-store"


def test_tls_enforced_even_when_secret_is_valid_and_public_http_override_denied(env, monkeypatch):
    _, _, headers, _ = env
    local = TestClient(app, base_url="http://testserver", client=("127.0.0.1", 12345))
    assert local.get("/settings", headers=headers).status_code == 403
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    assert local.get("/settings", headers=headers).status_code == 200
    public = TestClient(app, base_url="http://127.0.0.1", client=("8.8.8.8", 12345))
    assert public.get("/settings", headers=headers).status_code == 403


@pytest.mark.parametrize("scheme,peer,allow_lan,expected", [
    ("https", "192.0.2.10", False, 200),
    ("http", "192.168.4.27", False, 403),
    ("http", "192.168.4.27", True, 200),
    ("http", "192.0.2.10", True, 403),
])
def test_private_chat_and_management_share_transport_policy(env, monkeypatch, scheme, peer, allow_lan, expected):
    service, _, auth, _ = env
    if allow_lan:
        monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    client = TestClient(app, base_url=f"{scheme}://testserver", client=(peer, 12345))
    assert client.get("/settings", headers=auth).status_code == expected
    token = "c" * 43
    response = client.post("/chat", headers={"X-B7-Device-Token": token}, json={
        "message": "Hello", "conversation_id": "chat-" + "a" * 32})
    assert response.status_code == expected
    assert response.headers["Cache-Control"] == "no-store"
    assert token not in response.text
    assert (service.directory / service.owner(token)).exists() == (expected == 200)


@pytest.mark.parametrize("peer,allowed", [
    ("192.168.4.27", True), ("10.4.2.1", True), ("172.16.0.2", True),
    ("127.0.0.1", True), ("::1", True), ("fd12::2", True),
    ("::ffff:192.168.4.27", True), ("::ffff:8.8.8.8", False),
    ("8.8.8.8", False), ("172.32.0.1", False), ("0.0.0.0", False),
    ("::", False), ("192.0.2.1", False), ("169.254.1.1", False),
    ("2001:db8::1", False), ("not-an-address", False),
])
def test_development_http_requires_actual_lan_peer_not_forwarded_headers(env, monkeypatch, peer, allowed):
    _, _, headers, _ = env
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    client = TestClient(app, base_url="http://192.168.4.31:8000", client=(peer, 12345))
    spoofed = {**headers, "X-Forwarded-For": "192.168.4.27", "Forwarded": "for=192.168.4.27;proto=https",
               "X-Forwarded-Proto": "https"}
    assert client.get("/settings", headers=spoofed).status_code == (200 if allowed else 403)


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", "1 "])
def test_lan_http_is_disabled_unless_exactly_enabled(env, monkeypatch, value):
    _, _, headers, _ = env
    if value is not None:
        monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", value)
    client = TestClient(app, base_url="http://192.168.4.31:8000", client=("192.168.4.27", 12345))
    assert client.get("/settings", headers=headers).status_code == 403
    assert client.post("/device/register", headers=headers).status_code == 403


def test_pixel_lan_management_preserves_levels_auth_isolation_edit_export_and_delete(env, monkeypatch):
    service, _, headers, _ = env
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    client = TestClient(app, base_url="http://192.168.4.31:8000", client=("192.168.4.27", 12345))
    assert client.post("/device/register", headers=headers).status_code == 200
    assert client.post("/device/register", headers={"X-B7-Device-Token": A}).status_code == 401
    assert client.post("/memory/search", json={}).status_code == 401
    records = [seed(service, text=f"Astronomy level {level}", level=level) for level in range(1, 6)]
    other = seed(service, B, text="Another device confidential gardening interest")
    own_detail = client.get(f"/memory/{other.id}", headers=headers)
    assert own_detail.status_code == 200 and own_detail.json()["text"] != other.text
    for level in range(1, 6):
        result = client.post("/memory/search", headers=headers, json={"level": level})
        assert result.status_code == 200
        assert result.json()["items"][0]["level"] == level
        assert result.headers["Cache-Control"] == "no-store"
    target = records[-1]
    changed = client.put(f"/memory/{target.id}", headers=headers,
                         json={"revision": target.revision, "text": "I enjoy telescope building"})
    assert changed.status_code == 200 and changed.json()["level"] == 5
    exported = client.get("/memory/export", headers=headers)
    assert exported.status_code == 200
    assert "telescope building" in exported.text and "gardening" not in exported.text
    revision = changed.json()["revision"]
    assert client.request("DELETE", f"/memory/{target.id}", headers=headers,
                          json={"revision": revision, "confirmed": True}).status_code == 422
    assert client.request("DELETE", f"/memory/{target.id}", headers=headers,
                          json={"revision": revision, "confirmed": True, "include_permanent": True}).status_code == 200
    assert store(service, B).get(other.id).text == other.text
    # Removing the development opt-in immediately restores HTTPS-only management.
    monkeypatch.delenv("B7_ALLOW_INSECURE_MEMORY_HTTP")
    assert client.get("/memory/export", headers=headers).status_code == 403


def test_registration_proves_possession_of_secret_and_is_idempotent(env):
    service, client, headers, _ = env
    assert client.post("/device/register", headers=headers).json() == {"registered": True}
    assert store(service).list() == []
    assert client.post("/device/register", headers={"Authorization": "Bearer ../victim"}).status_code == 401


def test_five_collections_search_pagination_full_details_and_nonexpired_counts(env):
    service, client, headers, now = env
    records = [seed(service, text=f"Astronomy note {level}", level=level) for level in range(1, 6)]
    for level in range(1, 6):
        result = client.post("/memory/search", headers=headers, json={"level": level}).json()
        assert result["total"] == 1 and result["items"][0]["level"] == level
        assert result["counts"] == {str(i): 1 for i in range(1, 6)}
    result = client.post("/memory/search", headers=headers, json={"query": "ASTRONOMY", "limit": 2, "offset": 2}).json()
    assert result["total"] == 5 and len(result["items"]) == 2
    detail = client.get(f"/memory/{records[0].id}", headers=headers).json()
    assert detail["text"] == records[0].text and detail["created_at"] and detail["expires_at"]
    assert detail["evidence"][-1]["kind"] == "manual_level"
    now[0] += timedelta(hours=24)
    result = client.post("/memory/search", headers=headers, json={}).json()
    assert result["counts"]["1"] == 0
    assert client.get(f"/memory/{records[0].id}", headers=headers).status_code == 404


def test_search_treats_sql_and_wildcards_as_literal_data(env):
    service, client, headers, _ = env
    seed(service)
    for query in ("%' OR 1=1 --", "%", "_", "DROP TABLE memories"):
        result = client.post("/memory/search", headers=headers, json={"query": query})
        assert result.status_code == 200 and result.json()["total"] == 0
    assert len(store(service).list()) == 1


def test_edit_retains_l5_and_history_rejects_credentials_and_stale_revisions(env):
    service, client, headers, _ = env
    m = seed(service, level=5)
    changed = client.put(f"/memory/{m.id}", headers=headers, json={"revision": m.revision, "text": "I dislike astronomy"})
    assert changed.status_code == 200 and changed.json()["level"] == 5
    assert changed.json()["evidence"][-1]["details"]["previous_text"] == m.text
    assert client.put(f"/memory/{m.id}", headers=headers, json={"revision": m.revision, "text": "Outdated"}).status_code == 409
    assert client.put(f"/memory/{m.id}", headers=headers, json={"revision": 2, "text": "password: fake", "confirm_sensitive": True}).status_code == 422
    assert store(service).get(m.id).text == "I dislike astronomy"


def test_manual_l5_level_confirmation_downgrade_and_promotion_reasons(env):
    service, client, headers, _ = env
    m = seed(service, level=1)
    assert client.put(f"/memory/{m.id}", headers=headers, json={"revision": m.revision, "level": 5}).status_code == 422
    result = client.put(f"/memory/{m.id}", headers=headers, json={"revision": m.revision, "level": 5, "confirm_permanent": True})
    assert result.status_code == 200
    assert result.json()["expires_at"] is None
    assert result.json()["evidence"][-1]["details"]["reason"]
    revision = result.json()["revision"]
    assert client.put(f"/memory/{m.id}", headers=headers, json={"revision": revision, "level": 2}).status_code == 422
    changed = client.put(f"/memory/{m.id}", headers=headers, json={"revision": revision, "level": 2, "confirm_permanent": True})
    assert changed.json()["level"] == 2 and changed.json()["expires_at"] is not None


def test_individual_delete_never_silently_deletes_l5(env):
    service, client, headers, _ = env
    m = seed(service, level=5)
    body = {"revision": m.revision, "confirmed": True}
    assert client.request("DELETE", f"/memory/{m.id}", headers=headers, json=body).status_code == 422
    body["include_permanent"] = True
    assert client.request("DELETE", f"/memory/{m.id}", headers=headers, json=body).json() == {"deleted": True}
    assert store(service).get(m.id) is None


def test_failed_deletion_rolls_back_record_opt_out_and_privacy_epoch(env, monkeypatch):
    service, client, headers, _ = env
    memory = seed(service, level=5)
    own = store(service)
    epoch = service._epoch(own)
    real_delete = own.delete

    def fail_after_delete(memory_id):
        assert real_delete(memory_id)
        raise sqlite3.OperationalError("synthetic write failure")

    monkeypatch.setattr(own, "delete", fail_after_delete)
    body = {"revision": memory.revision, "confirmed": True, "include_permanent": True}
    denied = client.request("DELETE", f"/memory/{memory.id}", headers=headers, json=body)
    assert denied.status_code == 503
    assert own.get(memory.id) == memory
    assert service._epoch(own) == epoch
    with own._read() as db:
        assert db.execute("SELECT COUNT(*) FROM chat_optouts").fetchone()[0] == 0


def test_bulk_delete_selected_levels_and_all_require_explicit_confirmation(env):
    service, client, headers, _ = env
    for level in range(1, 6):
        seed(service, text=f"Memory for level {level}", level=level)
    assert client.post("/memory/delete-levels", headers=headers, json={"levels": [1, 2]}).status_code == 422
    result = client.post("/memory/delete-levels", headers=headers, json={"levels": [1, 2], "confirmed": True})
    assert result.json()["deleted"] == 2
    assert {m.level for m in store(service).list()} == {3, 4, 5}
    body = {"levels": [1, 2, 3, 4, 5], "confirmed": True}
    assert client.post("/memory/delete-levels", headers=headers, json=body).status_code == 422
    body["include_permanent"] = True
    assert client.post("/memory/delete-levels", headers=headers, json=body).json()["deleted"] == 3


def test_export_full_json_without_snapshot_copy_or_other_device_data(env):
    service, client, headers, _ = env
    a = seed(service)
    seed(service, B, text="Another device private memory")
    result = client.get("/memory/export", headers=headers)
    assert result.status_code == 200 and result.headers["Cache-Control"] == "no-store"
    assert result.json()["schema_version"] == 1
    assert [m["id"] for m in result.json()["memories"]] == [a.id]
    assert result.json()["memories"][0]["evidence"]
    assert "Another device" not in result.text
    assert not list(service.directory.rglob("*.json"))


def test_isolation_for_all_mutations_settings_and_namespace_overrides(env):
    service, client, headers, _ = env
    victim = seed(service, B, text="Private gardening interest", level=5)
    assert client.get(f"/memory/{victim.id}", headers=headers).status_code == 404
    assert client.put(f"/memory/{victim.id}", headers=headers, json={"revision": 1, "text": "changed"}).status_code == 404
    assert client.post("/memory/search", headers=headers, json={"owner": service.owner(B)}).status_code == 422
    body = DeviceSettings().model_dump()
    body["personality"]["humor"] = 4
    assert client.put("/settings", headers=headers, json=body).status_code == 200
    assert client.get("/settings", headers={"Authorization": "Bearer " + B}).json()["personality"]["humor"] == 2
    assert store(service, B).get(victim.id).text == victim.text


def test_settings_persist_all_groups_and_reject_unknown_or_invalid_values(env):
    service, client, headers, _ = env
    body = DeviceSettings().model_dump()
    body["personality"]["sarcasm"] = 4
    body["behavior"].update(natural_style=False, follow_up_frequency="never", verbosity="detailed", history_retention="7d")
    body["proactive"].update(enabled=True, teasing=4, check_in="daily", quiet_start="21:30", quiet_end="09:00", daily_limit=3)
    body["general"]["dark_mode"] = "dark"
    body["voice"].update(voice_name="calm", speed="slow")
    assert client.put("/settings", headers=headers, json=body).json() == body
    app.state.memory = ChatMemory(service.directory, clock=service.clock)
    assert client.get("/settings", headers=headers).json() == body
    for group, key, value in (("proactive", "quiet_start", "25:99"), ("proactive", "daily_limit", 99),
                               ("general", "dark_mode", "rainbow"), ("personality", "custom_instructions", "unknown")):
        bad = json.loads(json.dumps(body)); bad[group][key] = value
        assert client.put("/settings", headers=headers, json=bad).status_code == 422
    assert client.get("/settings", headers=headers).json() == body


def test_saved_personality_and_behavior_drive_real_provider_payload(env, monkeypatch):
    _, client, headers, _ = env
    body = DeviceSettings().model_dump()
    body["personality"]["sarcasm"] = 0
    body["behavior"].update(follow_up_frequency="never", verbosity="detailed", history_retention="off")
    client.put("/settings", headers=headers, json=body)
    monkeypatch.setenv("GROQ_API_KEY", "backend-test")
    captured = []

    async def complete(messages):
        captured.append(messages)
        return "A useful answer."

    monkeypatch.setattr(provider, "complete", complete)
    response = client.post("/chat", headers={"X-B7-Device-Token": A}, json={
        "message": "Hello", "conversation_id": "chat-" + "a" * 32,
        "history": [{"role": "user", "content": "Old context"}],
    })
    assert response.status_code == 200
    assert "Do not use sarcasm" in captured[0][0]["content"]
    assert "thorough, clearly structured" in captured[0][0]["content"]
    assert "Do not ask optional follow-up questions" in captured[0][0]["content"]
    assert all(item["content"] != "Old context" for item in captured[0])


def test_local_behavior_overrides_apply_and_sensitive_turns_are_not_approved_for_cache(env):
    _, client, _, _ = env
    body = {"message": "Hello", "behavior": {"history_retention": "24h"}}
    assert client.post("/chat", json=body).json()["history_allowed"] is True
    body["message"] = "My password is fake"
    assert client.post("/chat", json=body).json().get("history_allowed", False) is False


def test_management_change_invalidates_inflight_chat_and_protects_forgotten_history(env):
    service, client, headers, _ = env
    memory = seed(service)
    plan = service.prepare(A, "chat-" + "a" * 32, "I enjoy astronomy", [])
    assert client.request("DELETE", f"/memory/{memory.id}", headers=headers,
                          json={"revision": memory.revision, "confirmed": True}).status_code == 200
    reply, reset = service.finish(plan, "I enjoy astronomy", "You like astronomy")
    assert reset and "astronomy" not in reply
    assert store(service).list() == []


def test_cleanup_never_removes_l4_or_l5_and_storage_reports_shared_budget(env):
    service, client, headers, now = env
    seed(service, text="Temporary fact", level=1)
    seed(service, text="Long-term fact", level=4)
    seed(service, text="Permanent fact", level=5)
    now[0] += timedelta(days=1000)
    assert client.post("/memory/cleanup", headers=headers).json()["deleted"] == 1
    assert {m.level for m in store(service).list()} == {4, 5}
    stats = client.get("/memory/storage", headers=headers).json()
    assert 0 < stats["device_bytes"] <= stats["shared_used_bytes"] <= stats["budget_bytes"] == 1_000_000_000


def test_authorization_secret_cannot_be_saved_even_with_explicit_sensitive_flag(env):
    service, client, headers, _ = env
    memory = seed(service)
    response = client.put(f"/memory/{memory.id}", headers=headers,
                          json={"revision": memory.revision, "text": A, "confirm_sensitive": True})
    assert response.status_code == 422
    assert store(service).get(memory.id).text == memory.text


def test_full_storage_still_allows_cold_read_and_streamed_recovery_export(tmp_path, monkeypatch):
    service = ChatMemory(tmp_path / "small", budget_bytes=524288)
    monkeypatch.setitem(app.state._state, "memory", service)
    client = TestClient(app, base_url="https://testserver")
    headers = {"Authorization": "Bearer " + A}
    client.post("/device/register", headers=headers)
    memory = seed(service, level=5)
    with (service.directory / "out-of-band.bin").open("wb") as file:
        file.truncate(524288)
    app.state.memory = ChatMemory(service.directory, budget_bytes=524288)
    result = client.get("/memory/export", headers=headers)
    assert result.status_code == 200 and result.json()["memories"][0]["id"] == memory.id
    assert client.get(f"/memory/{memory.id}", headers=headers).json()["level"] == 5


def test_chat_importance_or_activity_changes_invalidate_stale_management_revision(env):
    service, client, headers, _ = env
    memory = seed(service, level=1)
    updated = store(service).remember(memory.text, memory.category, "explicit-new", permanent=True, permanent_confirmed=True)
    assert updated.revision > memory.revision
    assert client.put(f"/memory/{memory.id}", headers=headers,
                      json={"revision": memory.revision, "text": "Stale overwrite"}).status_code == 409
    activity = client.put(f"/memory/{memory.id}", headers=headers,
                          json={"revision": updated.revision, "activity": "paused"})
    assert activity.status_code == 200 and activity.json()["revision"] > updated.revision
    assert client.put(f"/memory/{memory.id}", headers=headers,
                      json={"revision": updated.revision, "activity": "active"}).status_code == 409
