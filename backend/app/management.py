"""Private management API: secret bearer capabilities, TLS, one existing device store."""
from contextlib import contextmanager
from dataclasses import asdict
import json
import ipaddress
import os
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .memory import MemoryConflict, PrivacyError, StorageBudgetExceeded
from .settings_model import DeviceSettings
from .memory_diagnostics import enabled as diagnostics_enabled, metadata, event

router = APIRouter()


_LAN_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def trusted_lan_peer(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    # is_private also includes unspecified/documentation/reserved addresses.
    # Only real LAN ranges and loopback qualify for the development exception.
    return address.is_loopback or any(
        address.version == network.version and address in network for network in _LAN_NETWORKS
    )


def require_private_transport(request: Request):
    if request.url.scheme == "https":
        return
    local_peer = request.client is not None and trusted_lan_peer(request.client.host)
    if os.getenv("B7_ALLOW_INSECURE_MEMORY_HTTP") != "1" or not local_peer:
        raise HTTPException(403, "Private B7 access requires HTTPS. Trusted LAN testing requires a private client address and backend B7_ALLOW_INSECURE_MEMORY_HTTP=1.")


def authenticate(request: Request, authorization: str | None, *, allow_new=False) -> tuple[object, str, str]:
    # A namespace/device ID is never accepted as authentication. Possession of the
    # high-entropy secret is required, and it must already own a registered store.
    if request.app.state.phone_memory_only:
        raise HTTPException(404, "Legacy memory routes are disabled on this backend.")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Private device authorization required.", headers={"WWW-Authenticate": "Bearer"})
    token = authorization[7:]
    service = request.app.state.memory
    try:
        owner = service.owner(token)
    except ValueError:
        raise HTTPException(401, "Invalid private device authorization.") from None
    if not allow_new and not (service.directory / owner / "memory.sqlite3").is_file():
        raise HTTPException(401, "Invalid private device authorization.")
    require_private_transport(request)
    return service, owner, token


@contextmanager
def private_store(request, authorization, *, allow_new=False):
    service, owner, token = authenticate(request, authorization, allow_new=allow_new)
    try:
        with service._scope():
            store, _ = service._store(owner)
            yield service, owner, token, store
    except (PrivacyError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from None
    except MemoryConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "Memory not found or expired.") from None
    except StorageBudgetExceeded:
        raise HTTPException(507, "Shared memory budget has no safe write headroom. No protected memories were evicted.") from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "Memory storage is unavailable. Retry after checking the backend.") from None


def read_settings(store) -> DeviceSettings:
    with store._read() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_settings'").fetchone()
        row = db.execute("SELECT payload FROM device_settings WHERE id=1").fetchone() if exists else None
    return DeviceSettings.model_validate_json(row[0]) if row else DeviceSettings()


@contextmanager
def private_change(service, owner, store):
    """Commit the management change and its privacy epoch together."""
    with store.atomic() as db:
        yield db
        db.execute("UPDATE chat_options SET value=value+1 WHERE key='epoch'")
    for key in list(service._contexts):
        if key[0] == owner:
            del service._contexts[key]
    commands = service._stores[owner][1]
    with commands._lock:
        commands._pending.clear()


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Search(Body):
    level: int | None = Field(default=None, ge=1, le=5)
    query: str = Field(default="", max_length=200)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=25, ge=1, le=50)


class Edit(Body):
    revision: int = Field(ge=1)
    text: str | None = Field(default=None, min_length=1, max_length=8000)
    level: int | None = Field(default=None, ge=1, le=5)
    activity: Literal["active", "paused", "discontinued", "unknown"] | None = None
    confirm_permanent: bool = False
    confirm_sensitive: bool = False

    @model_validator(mode="after")
    def one_change(self):
        if sum(value is not None for value in (self.text, self.level, self.activity)) != 1:
            raise ValueError("Submit exactly one text, level or activity change.")
        return self


class Delete(Body):
    revision: int = Field(ge=1)
    confirmed: bool = False
    include_permanent: bool = False


class BulkDelete(Body):
    levels: list[int] = Field(min_length=1, max_length=5)
    confirmed: bool = False
    include_permanent: bool = False

    @model_validator(mode="after")
    def valid_levels(self):
        if any(type(level) is not int or level not in range(1, 6) for level in self.levels):
            raise ValueError("Choose levels 1 through 5.")
        return self


Auth = Annotated[str | None, Header(alias="Authorization")]


@router.get("/memory/diagnostics")
def diagnostics(request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (service, owner, _, store):
        if not diagnostics_enabled():
            raise HTTPException(404, "Development diagnostics are disabled.")
        return {**metadata(service, owner), "counts": store.browse(limit=1)["counts"],
                "https": request.url.scheme == "https"}


@router.post("/device/register")
def register(request: Request, authorization: Auth = None):
    """Idempotent self-enrollment of a random secret, not of a public device ID."""
    with private_store(request, authorization, allow_new=True):
        return {"registered": True}


@router.get("/settings")
def get_settings(request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (_, _, _, store):
        return read_settings(store)


@router.put("/settings")
def put_settings(body: DeviceSettings, request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (_, _, _, store):
        # Credentials, backend addresses and OS permission grants are not settings payloads.
        with store._write() as db:
            db.execute("CREATE TABLE IF NOT EXISTS device_settings (id INTEGER PRIMARY KEY CHECK(id=1),payload TEXT NOT NULL)")
            db.execute("INSERT INTO device_settings VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                       (body.model_dump_json(),))
        return body


@router.post("/memory/search")
def search(body: Search, request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (service, owner, _, store):
        result = store.browse(level=body.level, query=body.query, offset=body.offset, limit=body.limit)
        if diagnostics_enabled():
            result["diagnostics"] = metadata(service, owner)
        event("management_response", displayed=len(result["items"]))
        return result


@router.get("/memory/storage")
def storage(request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (_, _, _, store):
        own = sum(path.stat().st_size for path in store.directory.rglob("*") if path.is_file())
        return {"device_bytes": own, "shared_used_bytes": store.storage_bytes(), "budget_bytes": store.budget_bytes}


@router.get("/memory/export")
def export(request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (_, _, _, store):
        return StreamingResponse(store.export_chunks(), media_type="application/json",
                                 headers={"Content-Disposition": 'attachment; filename="b7-memories.json"', "Cache-Control": "no-store"})


@router.post("/memory/cleanup")
def cleanup(request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (_, _, _, store):
        return {"deleted": len(store.expire())}


@router.post("/memory/delete-levels")
def delete_levels(body: BulkDelete, request: Request, authorization: Auth = None):
    if not body.confirmed or (5 in body.levels and not body.include_permanent):
        raise HTTPException(422, "Explicit deletion confirmation is required, including permanent memories when selected.")
    with private_store(request, authorization) as (service, owner, _, store):
        with private_change(service, owner, store) as db:
            if set(body.levels) == {1, 2, 3, 4, 5}:
                count = store.reset()
            else:
                slots = ",".join("?" for _ in body.levels)
                count = db.execute(f"DELETE FROM memories WHERE level IN ({slots})", body.levels).rowcount
        return {"deleted": count}


@router.get("/memory/{memory_id}")
def detail(memory_id: int, request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (_, _, _, store):
        memory = store.get(memory_id)
        if memory is None:
            raise HTTPException(404, "Memory not found or expired.")
        return asdict(memory)


@router.put("/memory/{memory_id}")
def edit(memory_id: int, body: Edit, request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (service, owner, token, store):
        memory = store.get(memory_id)
        if memory is None:
            raise HTTPException(404, "Memory not found or expired.")
        if body.revision != memory.revision:
            raise HTTPException(409, "Memory changed. Refresh before editing.")
        if body.text is not None and token in body.text:
            raise HTTPException(422, "Private authorization credentials cannot be stored as memories.")
        if body.level is not None and (body.level == 5 or memory.level == 5) and not body.confirm_permanent:
            raise HTTPException(422, "Explicit confirmation is required to enter or leave permanent memory.")
        with private_change(service, owner, store):
            if body.text is not None:
                result = store.correct(memory_id, body.text, "settings-edit", confirm_sensitive=body.confirm_sensitive)
            elif body.level is not None:
                result = store.set_level(memory_id, body.level, "settings-level", permanent_confirmed=body.confirm_permanent)
            else:
                result = store.set_activity(memory_id, body.activity, "settings-activity")
        return asdict(result)


@router.delete("/memory/{memory_id}")
def delete(memory_id: int, body: Delete, request: Request, authorization: Auth = None):
    with private_store(request, authorization) as (service, owner, token, store):
        memory = store.get(memory_id)
        if memory is None:
            raise HTTPException(404, "Memory not found or expired.")
        if memory.revision != body.revision:
            raise HTTPException(409, "Memory changed. Refresh before deleting.")
        if not body.confirmed or (memory.level == 5 and not body.include_permanent):
            raise HTTPException(422, "Explicit deletion confirmation is required, including permanent memory.")
        fingerprint = service._fingerprint(token, memory.text, memory.category)
        with private_change(service, owner, store) as db:
            db.execute("INSERT OR IGNORE INTO chat_optouts VALUES(?)", (fingerprint,))
            if not store.delete(memory_id):
                raise KeyError(memory_id)
        return {"deleted": True}
