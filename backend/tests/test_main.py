import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import provider
import json
from pathlib import Path
from app.chat_memory import ChatMemory

client = TestClient(app, base_url="https://testserver")


def android_payload():
    # Also compared against the actual Kotlin HttpURLConnection request in ChatApiTest.
    return json.loads((Path(__file__).parent / "fixtures/android_chat.json").read_text())


def phone_payload(allow_writes):
    payload = json.loads((Path(__file__).parent / "fixtures/android_phone_chat.json").read_text())
    if not allow_writes:
        payload["phone_memory"] = {"records": [], "allow_writes": False}
    return payload


@pytest.mark.parametrize("phone_only", [False, True])
@pytest.mark.parametrize("allow_writes", [False, True])
def test_android_phone_contract_accepts_memory_on_and_off(phone_only, allow_writes, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setitem(app.state._state, "phone_memory_only", phone_only)
    # Fail if the phone request attempts to use a legacy SQLite service.
    monkeypatch.setitem(app.state._state, "memory", None)
    response = client.post("/chat", json=phone_payload(allow_writes), headers={"X-B7-Device-Token": "a" * 43})
    assert response.status_code == 200, response.json()
    assert response.json()["phone_memory"] == {"proposals": [], "recall_terms": []}
    assert "memory_write" not in response.json()


@pytest.mark.parametrize("allow_writes", [False, True])
def test_pre_phone_memory_backend_rejects_the_android_wire_request(allow_writes):
    from fastapi import FastAPI
    from pydantic import ConfigDict, create_model
    from app.main import ChatRequest

    legacy_request = create_model("PrePhoneChatRequest", __config__=ConfigDict(extra="forbid"),
        **{name: (field.annotation, field) for name, field in ChatRequest.model_fields.items() if name != "phone_memory"})
    legacy_app = FastAPI()

    @legacy_app.post("/chat")
    def legacy_chat(request: legacy_request):
        return {"mode": "demo", "reply": request.message}

    legacy_client = TestClient(legacy_app)
    assert legacy_client.post("/chat", json=android_payload()).status_code == 200
    result = legacy_client.post("/chat", json=phone_payload(allow_writes))
    assert result.status_code == 422
    error, = result.json()["detail"]
    assert error["loc"] == ["body", "phone_memory"]
    assert error["type"] == "extra_forbidden"


def test_full_android_hello_contract(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setitem(app.state._state, "memory", ChatMemory(tmp_path / "memory"))
    response = client.post("/chat", json=android_payload(), headers={"X-B7-Device-Token": "a" * 43})
    assert response.status_code == 200, response.json()
    assert response.json()["mode"] == "demo"
    assert "Hello" in response.json()["reply"]


def test_android_hello_reproduces_live_pre_behavior_schema_failure():
    # Live Pixel backend on 2026-11-27 advertised these fields without behavior.
    # Preserve strict validation: deploy/restart current code rather than ignoring preferences.
    from fastapi import FastAPI
    from pydantic import ConfigDict, create_model
    from app.main import ChatRequest

    legacy_model = create_model("PreBehaviorChatRequest", __config__=ConfigDict(extra="forbid"),
        **{name: (field.annotation, field) for name, field in ChatRequest.model_fields.items() if name != "behavior"})
    old_app = FastAPI()

    @old_app.post("/chat")
    def old_chat(request: legacy_model):
        return {"mode": "demo", "reply": request.message}

    response = TestClient(old_app).post("/chat", json=android_payload())
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["loc"] == ["body", "behavior"]
    assert error["type"] == "extra_forbidden"


@pytest.mark.parametrize("field,value,location,error_type", [
    ("conversation_id", "not-a-chat-id", ["body", "conversation_id"], "string_pattern_mismatch"),
    ("behavior", {"verbosity": "invalid"}, ["body", "behavior", "verbosity"], "literal_error"),
    ("personality", {"humor": 2.5}, ["body", "personality", "humor"], "int_type"),
    ("history", [{"role": "system", "content": "earlier"}], ["body", "history", 0, "role"], "literal_error"),
])
def test_hello_can_fail_validation_for_fields_other_than_message(field, value, location, error_type):
    payload = android_payload()
    payload[field] = value
    response = client.post("/chat", json=payload)
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert errors[0]["loc"] == location
    assert errors[0]["type"] == error_type

def test_health(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert client.get("/health").json() == {"status": "ok", "mode": "demo", "phone_memory_protocol": 1}

def test_demo_chat(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    response = client.post("/chat", json={"message": "Hello"})
    assert response.status_code == 200
    assert response.json()["mode"] == "demo"
    assert "Hello" in response.json()["reply"]

def test_validation():
    assert client.post("/chat", json={"message": ""}).status_code == 422
    assert client.post("/chat", json={"message": "x", "history": [{"role": "system", "content": "hack"}]}).status_code == 422


@pytest.mark.parametrize("message", ["   ", "x" * 8001])
def test_invalid_message(message):
    assert client.post("/chat", json={"message": message}).status_code == 422


def test_history_limit():
    history = [{"role": "user", "content": "hi"}] * 9
    assert client.post("/chat", json={"message": "hi", "history": history}).status_code == 422


def test_whitespace_key_is_demo(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "  ")
    assert client.get("/health").json()["mode"] == "demo"
    assert client.post("/chat", json={"message": "hi"}).json()["mode"] == "demo"


def test_max_length_demo_reply_can_be_reused_as_history(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    response = client.post("/chat", json={"message": "x" * 8000})
    assert response.status_code == 200
    followup = client.post("/chat", json={"message": "next", "history": [
        {"role": "user", "content": "x" * 8000},
        {"role": "assistant", "content": response.json()["reply"]},
    ]})
    assert followup.status_code == 200


def mock_groq(monkeypatch, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setenv("GROQ_API_KEY", "backend-test-key")
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs
    ))


def test_groq_chat_contract(monkeypatch):
    import json
    from app.personality import PERSONALITY

    def respond(request):
        assert str(request.url) == provider.API_URL
        assert request.headers["Authorization"] == "Bearer backend-test-key"
        payload = json.loads(request.content)
        assert payload["model"] == "test-qwen"
        assert payload["messages"] == [
            {"role": "system", "content": PERSONALITY},
            {"role": "user", "content": "Earlier"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "Next"},
        ]
        return httpx.Response(200, json={"choices": [{"message": {"content": " Reply "}}]})

    monkeypatch.setenv("GROQ_MODEL", "test-qwen")
    mock_groq(monkeypatch, respond)
    assert client.get("/health").json()["mode"] == "groq"
    response = client.post("/chat", json={"message": " Next ", "history": [
        {"role": "user", "content": "Earlier"},
        {"role": "assistant", "content": "Hello"},
    ]})
    assert response.status_code == 200
    assert response.json() == {"reply": "Reply", "mode": "groq"}


@pytest.mark.parametrize("status,body", [
    (401, {"error": "backend-test-key"}),
    (429, {}), (500, {}), (200, {}),
    (200, {"choices": []}),
    (200, {"choices": [{"message": {"content": " "}}]}),
    (200, {"choices": [{"message": {"content": None}}]}),
])
def test_provider_errors_are_safe(monkeypatch, status, body):
    mock_groq(monkeypatch, lambda request: httpx.Response(status, json=body))
    response = client.post("/chat", json={"message": "Hi"})
    assert response.status_code == 502
    assert response.json() == {"detail": "AI provider unavailable. Try again shortly."}


def test_provider_timeout(monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("private provider details", request=request)

    mock_groq(monkeypatch, timeout)
    response = client.post("/chat", json={"message": "Hi"})
    assert response.status_code == 502
    assert "private" not in response.text


def test_provider_invalid_json(monkeypatch):
    mock_groq(monkeypatch, lambda request: httpx.Response(200, text="not JSON"))
    assert client.post("/chat", json={"message": "Hi"}).status_code == 502
