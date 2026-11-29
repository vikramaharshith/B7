from pathlib import Path
import sqlite3
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from app.chat_memory import ChatMemory
from app.deployment import production_config
from app.main import app
from app.memory_snapshot import restore, snapshot
from app import provider, serve
from app.serve import mounted_memory_path

HOST = "b7.example.net"
TOKEN_A, TOKEN_B, UNKNOWN = "A" * 43, "B" * 43, "X" * 43
EDGE = {"X-Forwarded-Host": HOST, "X-Forwarded-Proto": "https", "X-Railway-Edge": "iad1"}
RENDER_HOST = "b7-test.onrender.com"
RENDER_TLS = {"X-Forwarded-Proto": "https"}
PHONE_CHAT = {"message": "Hello", "conversation_id": "chat-" + "b" * 32, "phone_memory": {"records": []}}


@pytest.fixture
def render(monkeypatch):
    config = {
        "RENDER": "true", "RENDER_EXTERNAL_HOSTNAME": RENDER_HOST, "B7_PUBLIC_HOST": RENDER_HOST,
        "B7_PRODUCTION": "1", "B7_INGRESS": "render-free", "B7_PHONE_MEMORY_ONLY": "1",
        "B7_ALLOW_INSECURE_MEMORY_HTTP": "0", "B7_MEMORY_DIAGNOSTICS": "0",
        "B7_ALLOWED_DEVICE_OWNERS": ChatMemory.owner(TOKEN_A),
    }
    for name, value in config.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setitem(app.state._state, "production", production_config())
    monkeypatch.setitem(app.state._state, "phone_memory_only", True)
    monkeypatch.setitem(app.state._state, "memory", None)
    return TestClient(app, base_url=f"http://{RENDER_HOST}", client=("10.0.0.4", 12345))


@pytest.fixture
def render_diagnostics(render, monkeypatch):
    monkeypatch.setenv("B7_RENDER_INGRESS_DIAGNOSTICS", "1")
    monkeypatch.setitem(app.state._state, "production", production_config())
    return render


@pytest.mark.parametrize("peer,headers,check", [
    ("10.0.0.4", {"Host": "private-host.invalid"}, "host_mismatch"),
    ("127.0.0.1", RENDER_TLS, "socket_peer_loopback"),
    ("198.51.100.4", RENDER_TLS, "socket_peer_noninternal"),
    ("10.0.0.4", {}, "forwarded_proto_missing"),
    ("10.0.0.4", {"X-Forwarded-Proto": "private-header-value"}, "forwarded_proto_not_https"),
    ("10.0.0.4", {"X-Forwarded-Proto": "https,http"}, "forwarded_proto_multiple_values"),
    ("10.0.0.4", [("X-Forwarded-Proto", "https"), ("X-Forwarded-Proto", "http")], "forwarded_proto_duplicate"),
])
def test_render_logs_first_transport_failure_without_request_data(render_diagnostics, caplog, peer, headers, check):
    client = TestClient(app, base_url=f"http://{RENDER_HOST}", client=(peer, 12345))
    response = client.post("/chat", headers=[
        ("X-B7-Device-Token", TOKEN_A), *(headers.items() if isinstance(headers, dict) else headers),
    ], json={**PHONE_CHAT, "message": "private-message-value",
             "phone_memory": {"records": [{"text": "private-memory-value"}]}})
    assert response.status_code == 403
    request_id = response.headers["X-B7-Request-ID"]
    assert [record.getMessage() for record in caplog.records if record.name == "uvicorn.error"] == [
        f"b7_render_chat_denied request_id={request_id} status=403 check={check}"]
    assert all(value not in caplog.text for value in (TOKEN_A, peer, RENDER_HOST, "private-"))
    assert check not in response.text


def test_render_distinguishes_enrollment_denial_without_calling_provider(render_diagnostics, caplog, monkeypatch):
    monkeypatch.setattr(provider, "api_key", lambda: pytest.fail("Denied request reached the handler"))
    for token, check in [(None, "device_token_missing"), ("invalid", "device_token_invalid"),
                         (UNKNOWN, "device_not_enrolled")]:
        headers = {**RENDER_TLS, **({"X-B7-Device-Token": token} if token is not None else {})}
        response = render_diagnostics.post("/chat", headers=headers, json=PHONE_CHAT)
        assert response.status_code == 401
        request_id = response.headers["X-B7-Request-ID"]
        assert caplog.records[-1].getMessage() == (
            f"b7_render_chat_denied request_id={request_id} status=401 check={check}")
    assert UNKNOWN not in caplog.text


def test_render_health_and_denials_do_not_log_when_diagnostics_disabled(render, caplog, monkeypatch):
    monkeypatch.delenv("B7_RENDER_INGRESS_DIAGNOSTICS", raising=False)
    monkeypatch.setitem(app.state._state, "production", production_config())
    assert render.get("/health").status_code == 200
    assert render.post("/chat", json=PHONE_CHAT).status_code == 403
    assert "b7_render_chat_denied" not in caplog.text


def test_render_edge_accepts_https_only_and_authenticates(render):
    assert render.get("/health").json() == {"status": "ok", "mode": "demo", "phone_memory_protocol": 1}
    assert render.post("/chat", json=PHONE_CHAT, headers=RENDER_TLS).status_code == 401
    for invalid in (UNKNOWN, ChatMemory.owner(TOKEN_A)):
        assert render.post("/chat", json=PHONE_CHAT, headers={
            **RENDER_TLS, "X-B7-Device-Token": invalid,
        }).status_code == 401
    headers = {**RENDER_TLS, "X-B7-Device-Token": TOKEN_A}
    result = render.post("/chat", json=PHONE_CHAT, headers=headers)
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "no-store"
    assert result.json()["phone_memory"] == {"proposals": [], "recall_terms": []}
    assert render.post("/device/register", headers={**RENDER_TLS, **bearer(TOKEN_A)}).status_code == 404


@pytest.mark.parametrize("peer", ["198.51.100.4", "127.0.0.1", "::1", "::ffff:127.0.0.1", "unknown"])
def test_render_rejects_untrusted_direct_http_with_spoofed_headers(render, peer):
    direct = TestClient(app, base_url=f"http://{RENDER_HOST}", client=(peer, 12345))
    result = direct.post("/chat", json=PHONE_CHAT, headers={
        **RENDER_TLS, "X-Forwarded-Host": RENDER_HOST, "X-Forwarded-For": "10.0.0.4",
        "X-Railway-Edge": "iad1", "X-B7-Device-Token": TOKEN_A,
    })
    assert result.status_code == 403


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_render_loopback_headers_alone_cannot_prove_tls(
    render_diagnostics, monkeypatch, caplog, peer,
):
    monkeypatch.setattr(provider, "api_key", lambda: pytest.fail("Denied request reached the handler"))
    direct = TestClient(app, base_url=f"http://{RENDER_HOST}", client=(peer, 12345))
    response = direct.post("/chat", json=PHONE_CHAT, headers={
        **RENDER_TLS,
        "X-Forwarded-Host": RENDER_HOST,
        "Rndr-Id": "deadbeef-cafe-4bad",
        "CF-Ray": "deadbeef00000000-DFW",
        "X-B7-Device-Token": TOKEN_A,
    })
    assert response.status_code == 403
    assert caplog.records[-1].getMessage().endswith("status=403 check=socket_peer_loopback")


def test_render_gateway_authenticates_loopback_without_forwarding_headers(render, monkeypatch):
    key = "G" * 43
    monkeypatch.setenv("B7_RENDER_ORIGIN_KEY", key)
    config = production_config()
    assert key not in repr(config)
    monkeypatch.setitem(app.state._state, "production", config)
    client = TestClient(app, base_url=f"http://{RENDER_HOST}", client=("127.0.0.1", 12345))
    auth = ("X-B7-Device-Token", TOKEN_A)
    proof = ("X-B7-Origin-Key", key)
    for headers in ([auth], [auth, *RENDER_TLS.items()],
                    [auth, ("X-B7-Origin-Key", "A" * 43), *RENDER_TLS.items()],
                    [auth, proof, proof]):
        assert client.post("/chat", json=PHONE_CHAT, headers=headers).status_code == 403
    assert client.post("/chat", json=PHONE_CHAT, headers=[proof]).status_code == 401
    assert client.post("/chat", json=PHONE_CHAT, headers=[
        proof, ("X-B7-Device-Token", UNKNOWN),
    ]).status_code == 401
    never_inside = TestClient(app, base_url=f"http://{RENDER_HOST}", client=("198.51.100.3", 12345))
    assert never_inside.post("/chat", json=PHONE_CHAT, headers=[proof, auth]).status_code == 403
    assert render.post("/chat", json=PHONE_CHAT, headers=[auth, *RENDER_TLS.items()]).status_code == 403
    result = client.post("/chat", json=PHONE_CHAT, headers=[proof, auth])
    assert result.status_code == 200
    assert result.json()["phone_memory"] == {"proposals": [], "recall_terms": []}
    assert key not in result.text


def test_render_gateway_rejects_invalid_secret_configuration(render, monkeypatch):
    monkeypatch.setenv("B7_RENDER_ORIGIN_KEY", "short")
    with pytest.raises(RuntimeError, match="B7_RENDER_ORIGIN_KEY"):
        production_config()


def test_render_rejects_insecure_ambiguous_and_wrong_host_requests(render):
    auth = ("X-B7-Device-Token", TOKEN_A)
    for headers in ([auth], [auth, ("X-Forwarded-Proto", "http")],
                    [auth, ("X-Forwarded-Proto", "https,http")],
                    [auth, *RENDER_TLS.items(), ("X-Forwarded-Proto", "https")],
                    [auth, *RENDER_TLS.items(), ("Host", "elsewhere.onrender.com"),
                     ("X-Forwarded-Host", RENDER_HOST)]):
        assert render.post("/chat", json=PHONE_CHAT, headers=headers).status_code == 403


@pytest.mark.parametrize("name,value", [
    ("RENDER", "false"),
    ("B7_PRODUCTION", "0"),
    ("B7_PHONE_MEMORY_ONLY", "0"),
    ("B7_ALLOW_INSECURE_MEMORY_HTTP", "1"),
    ("B7_PUBLIC_HOST", "wrong.onrender.com"),
    ("B7_INGRESS", "railway"),
])
def test_render_rejects_insecure_startup(render, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError):
        serve.render_main()


def test_render_start_keeps_raw_socket_metadata(render, monkeypatch):
    calls = []
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setattr(serve.uvicorn, "run", lambda *args, **kwargs: calls.append(kwargs))
    serve.render_main()
    assert calls == [dict(host="0.0.0.0", port=10000, workers=1, proxy_headers=False, access_log=False)]


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("B7_PRODUCTION", "1")
    monkeypatch.setenv("B7_PUBLIC_HOST", HOST)
    monkeypatch.setenv("B7_ALLOWED_DEVICE_OWNERS", ",".join(map(ChatMemory.owner, (TOKEN_A, TOKEN_B))))
    for name in ("B7_ALLOW_INSECURE_MEMORY_HTTP", "B7_MEMORY_DIAGNOSTICS", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(app.state._state, "production", production_config())
    monkeypatch.setitem(app.state._state, "memory", ChatMemory(tmp_path / "cloud"))
    with TestClient(app, base_url=f"http://{HOST}", client=("10.0.0.1", 12345), headers=EDGE) as client:
        yield client


def test_production_fails_closed_on_bad_configuration(monkeypatch):
    monkeypatch.setenv("B7_PRODUCTION", "1")
    monkeypatch.setenv("B7_PUBLIC_HOST", HOST)
    monkeypatch.delenv("B7_ALLOWED_DEVICE_OWNERS", raising=False)
    monkeypatch.delenv("B7_MEMORY_DIAGNOSTICS", raising=False)
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    with pytest.raises(RuntimeError, match="B7_ALLOW_INSECURE_MEMORY_HTTP"):
        production_config()
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "0")
    assert not production_config().owners
    monkeypatch.setenv("B7_ALLOWED_DEVICE_OWNERS", TOKEN_A)
    with pytest.raises(RuntimeError, match="fingerprints"):
        production_config()


def test_cloud_edge_requires_https_and_matching_host(cloud, monkeypatch):
    monkeypatch.setenv("B7_ALLOW_INSECURE_MEMORY_HTTP", "1")
    raw = TestClient(app, base_url=f"http://{HOST}", client=("10.0.0.2", 12345))
    assert raw.get("/health").status_code == 200
    assert raw.post("/device/register", headers=bearer(TOKEN_A)).status_code == 403
    assert raw.post("/device/register", headers={**bearer(TOKEN_A), **EDGE,
                                                 "X-Forwarded-Host": "other.example.net"}).status_code == 403
    assert raw.post("/device/register", headers={**bearer(TOKEN_A), **EDGE,
                                                 "Host": "other.example.net"}).status_code == 403
    assert raw.post("/device/register", headers={**bearer(TOKEN_A), **EDGE,
                                                 "X-Railway-Edge": ""}).status_code == 403
    ambiguous = [*bearer(TOKEN_A).items(), *EDGE.items(), ("X-Forwarded-Proto", "http")]
    assert raw.post("/device/register", headers=ambiguous).status_code == 403
    public = TestClient(app, base_url=f"http://{HOST}", client=("8.8.8.8", 12345))
    assert public.post("/device/register", headers={**bearer(TOKEN_A), **EDGE}).status_code == 403
    assert cloud.post("/device/register", headers=bearer(TOKEN_A)).status_code == 200
    direct_tls = TestClient(app, base_url=f"https://{HOST}")
    assert direct_tls.get("/settings", headers=bearer(TOKEN_A)).status_code == 200


def test_enrollment_blocks_registration_and_provider_work(cloud):
    assert cloud.get("/health").status_code == 200
    for headers in ({}, {"X-B7-Device-Token": UNKNOWN}, {"X-B7-Device-Token": ChatMemory.owner(TOKEN_A)}):
        response = cloud.post("/chat", content=b"not parsed", headers=headers)
        assert response.status_code == 401
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-B7-Request-ID"]
    assert cloud.post("/device/register", headers=bearer(UNKNOWN)).status_code == 401
    assert not app.state.memory.directory.exists()
    assert cloud.get("/memory/export", headers=bearer(TOKEN_A)).status_code == 401


def test_cloud_chat_memory_isolation_and_restore(cloud, tmp_path, monkeypatch):
    for token in (TOKEN_A, TOKEN_B):
        assert cloud.post("/device/register", headers=bearer(token)).status_code == 200
    conversation = "chat-" + "1" * 32
    request = {"message": "Remember that I enjoy paper marbling.", "conversation_id": conversation}
    answer = cloud.post("/chat", headers={"X-B7-Device-Token": TOKEN_A}, json=request)
    assert answer.status_code == 200
    assert answer.json()["memory_write"]["level"] == 1
    assert cloud.get("/settings", headers=bearer(TOKEN_B)).status_code == 200
    original = app.state.memory.directory
    archive = tmp_path / "copy.b7-backup.zip"
    assert snapshot(original, archive) == 2
    destination = tmp_path / "restored"
    assert restore(archive, destination) == 2
    assert original.is_dir()
    monkeypatch.setitem(app.state._state, "memory", ChatMemory(destination))
    record = answer.json()["memory_write"]["id"]
    assert cloud.get(f"/memory/{record}", headers=bearer(TOKEN_A)).status_code == 200
    assert cloud.get(f"/memory/{record}", headers=bearer(TOKEN_B)).status_code == 404
    assert "paper marbling" in cloud.get("/memory/export", headers=bearer(TOKEN_A)).text
    assert "paper marbling" not in cloud.get("/memory/export", headers=bearer(TOKEN_B)).text
    with pytest.raises(ValueError):
        snapshot(original, archive)
    with pytest.raises(ValueError):
        restore(archive, destination)


def test_restore_rejects_unsafe_paths_and_corrupt_sqlite(tmp_path):
    archive = tmp_path / "copy.b7-backup.zip"
    destination = tmp_path / "restored"
    with ZipFile(archive, "w") as output:
        output.writestr("../escaping.sqlite3", "invalid")
    with pytest.raises(ValueError, match="paths"):
        restore(archive, destination)
    with ZipFile(archive, "w") as output:
        output.writestr(f"{ChatMemory.owner(TOKEN_A)}/memory.sqlite3", "not sqlite")
    with pytest.raises(sqlite3.DatabaseError):
        restore(archive, destination)
    assert not destination.exists()


def test_service_cannot_use_ephemeral_or_outside_storage(tmp_path):
    volume = tmp_path / "data"
    volume.mkdir()
    text = f"42 23 0:1 / {volume} rw - ext4 /dev/example rw"
    assert mounted_memory_path(volume / "memory", volume, text) == volume / "memory"
    with pytest.raises(RuntimeError, match="persistent volume"):
        mounted_memory_path(volume / "memory", volume, "")
    with pytest.raises(RuntimeError, match="directly under"):
        mounted_memory_path(Path(tmp_path / "memory"), volume, text)
