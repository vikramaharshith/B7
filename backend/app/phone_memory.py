"""Bounded projections and validated decisions for the Android-owned store."""
from datetime import UTC, datetime
import json
import sqlite3

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from . import autonomous_memory
from .management import Auth, authenticate
from .memory.policy import PrivacyError, check_text, normalize
from .memory_decisions import Category, RecordSnapshot, StrictModel

router = APIRouter()


class Projection(StrictModel):
    id: int = Field(gt=0, le=2_147_483_647)
    revision: int = Field(gt=0, le=2_147_483_647)
    text: str = Field(min_length=1, max_length=500)
    category: Category
    level: int = Field(ge=1, le=5)


class PhoneMemory(StrictModel):
    records: list[Projection] = Field(default_factory=list, max_length=3)
    allow_writes: bool = True


def safe_text(value, token):
    if token in value:
        return False
    try:
        check_text(value, "other", automatic=False, sensitivity="unknown")
        return True
    except (PrivacyError, ValueError):
        return False


def projected(memory, owner, token):
    if len({record.id for record in memory.records}) != len(memory.records):
        return ()
    return tuple(
        RecordSnapshot(record.id, owner, record.revision, record.text, record.category,
                       record.level, slot=(slot := autonomous_memory.slot(record.text)),
                       value=normalize(record.text).split(" is ", 1)[1] if slot else None)
        for record in memory.records
        if record.category != "sensitive" and token not in record.text
        and autonomous_memory.eligible_for_recall(record.text, record.category)
    )


def proposed(raw, owner, message, records):
    if raw is None:
        return [], []
    result = autonomous_memory.validate(raw, owner, message, records, datetime.now(UTC))
    if not result.valid:
        return [], []
    return ([proposal.model_dump(mode="json") for proposal in result.proposals
             if proposal.action in {"SAVE", "UPDATE"}],
            list(autonomous_memory.recall_terms(raw, message)) if not records else [])


def migration_stream(db, owner):
    """Export a consistent read-only snapshot including duplicate/consent metadata."""
    def line(payload):
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"

    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        get_optouts = "SELECT fingerprint FROM chat_optouts" if "chat_optouts" in tables else None
        opted_out = bool(get_optouts and db.execute(get_optouts + " LIMIT 1").fetchone())
        if "chat_options" in tables:
            options = dict(db.execute("SELECT key,value FROM chat_options"))
        else:
            options = {}
        last = db.execute("SELECT seq FROM sqlite_sequence WHERE name='memories'").fetchone()
        yield line({"schema_version": 1, "owner": owner, "legacy_optouts": opted_out,
                    "last_id": last[0] if last else 0,
                    "legacy_auto_disabled": bool(options.get("disabled", 0))})
        count = 0
        for row in db.execute("SELECT * FROM memories ORDER BY id"):
            record = dict(row)
            record["aliases"] = [alias[0] for alias in db.execute(
                "SELECT normalized FROM aliases WHERE memory_id=?", (row["id"],)
            )]
            record["evidence"] = [
                {**dict(event), "details": json.loads(event["details"]), "qualifies": bool(event["qualifies"])}
                for event in db.execute("SELECT * FROM evidence WHERE memory_id=? ORDER BY timestamp,id", (row["id"],))
            ]
            yield line({"record": record})
            count += 1
        yield line({"complete": count})
    finally:
        db.close()


@router.get("/memory/migration")
def migration(request: Request, authorization: Auth = None):
    service, owner, _ = authenticate(request, authorization)
    path = service.directory / owner / "memory.sqlite3"
    if path.resolve() != path or not path.is_file():
        raise HTTPException(404, "Legacy memory database unavailable.")
    try:
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        db.execute("SELECT id FROM memories LIMIT 1").fetchall()
    except sqlite3.Error:
        if "db" in locals():
            db.close()
        raise HTTPException(503, "Legacy memory snapshot unavailable.") from None
    return StreamingResponse(migration_stream(db, owner), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store"})
