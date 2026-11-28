"""Small, provider-independent SQLite memory store.

All data lives in a dedicated directory. SQLite serializes writers across store
instances. The shared cap includes every file in that directory; writes reserve
space for rollback journals and stop rather than evicting memories. Other clients
must not write files there outside this policy. No background thread is started.
"""
from __future__ import annotations

import json
import re
import sqlite3
import stat
from threading import local
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .models import Evidence, Memory, MemorySummary
from .policy import (ACTIVITIES, MAX_STORAGE_BYTES, TTL, MemoryConflict,
                     StorageBudgetExceeded, check_text, no_credentials, normalize, opaque_id, semantic_fact)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL, category TEXT NOT NULL,
        normalized TEXT NOT NULL, identity TEXT, value TEXT NOT NULL, fact_key TEXT,
        level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 5),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
        expires_at TEXT, activity TEXT NOT NULL CHECK(activity IN ('active','paused','discontinued','unknown')),
        revision INTEGER NOT NULL DEFAULT 1,
        CHECK((level <= 3 AND expires_at IS NOT NULL) OR (level >= 4 AND expires_at IS NULL)))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS memory_identity ON memories(category, identity) WHERE identity IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS memory_expiry ON memories(expires_at) WHERE expires_at IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS aliases (
        category TEXT NOT NULL, normalized TEXT NOT NULL,
        memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
        PRIMARY KEY(category, normalized))""",
    """CREATE TABLE IF NOT EXISTS identities (
        category TEXT NOT NULL, identity TEXT NOT NULL, value TEXT NOT NULL,
        memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
        PRIMARY KEY(category, identity))""",
    """CREATE TABLE IF NOT EXISTS evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, timestamp TEXT NOT NULL, day TEXT NOT NULL,
        context_id TEXT NOT NULL, text TEXT NOT NULL,
        qualifies INTEGER NOT NULL CHECK(qualifies IN (0,1)), details TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS evidence_memory ON evidence(memory_id, timestamp, id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS mention_day ON evidence(memory_id, context_id, day) WHERE kind='mention'",
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS exports (filename TEXT PRIMARY KEY)",
)


def stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class MemoryStore:
    def __init__(self, directory: str | Path, *, budget_bytes: int = MAX_STORAGE_BYTES,
                 clock: Callable[[], datetime] | None = None, budget_directory: str | Path | None = None):
        if type(budget_bytes) is not int or not 131072 <= budget_bytes <= MAX_STORAGE_BYTES:
            raise ValueError("Storage budget must be between 128 KiB and 1 GB.")
        self.directory = Path(directory).absolute()
        self._transaction = local()
        self.budget_directory = Path(budget_directory).absolute() if budget_directory else self.directory
        if not self.directory.is_relative_to(self.budget_directory) or self.budget_directory.is_symlink():
            raise ValueError("Memory storage must be inside its shared budget directory.")
        if self.directory.is_symlink():
            raise ValueError("Memory storage must not be a symbolic link.")
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "memory.sqlite3"
        self.budget_bytes = budget_bytes
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        # Opening an initialized store for browsing/export must not require new
        # journal headroom. This also avoids schema writes on every cache reopen.
        if self.path.is_file():
            with self._read() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if version == 1 and {"memories", "aliases", "identities", "evidence", "settings", "exports"} <= names:
                    existing = db.execute("SELECT value FROM settings WHERE key='budget_bytes'").fetchone()
                    if not existing or existing[0] != budget_bytes:
                        raise ValueError("All stores sharing a directory must use the same storage budget.")
                    return
        with self._write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError("Unsupported memory schema version.")
            for statement in _SCHEMA:
                db.execute(statement)
            existing = db.execute("SELECT value FROM settings WHERE key='budget_bytes'").fetchone()
            if existing and existing[0] != budget_bytes:
                raise ValueError("All stores sharing a directory must use the same storage budget.")
            db.execute("INSERT OR IGNORE INTO settings VALUES('budget_bytes', ?)", (budget_bytes,))
            db.execute("PRAGMA user_version=1")

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Memory clock must return timezone-aware datetimes.")
        return value.astimezone(timezone.utc)

    def _files(self):
        for path in self.budget_directory.rglob("*"):
            try:
                info = path.lstat()
            except FileNotFoundError:
                # Another connection may have just removed its rollback journal.
                continue
            if stat.S_ISLNK(info.st_mode):
                raise ValueError("Symbolic links are not allowed in shared memory storage.")
            if stat.S_ISREG(info.st_mode):
                yield path, info.st_size

    def storage_bytes(self) -> int:
        return sum(size for _, size in self._files())

    def _other_bytes(self) -> int:
        sqlite_files = {self.path, Path(str(self.path) + "-journal"),
                        Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")}
        return sum(size for path, size in self._files() if path not in sqlite_files)

    def _connect(self):
        # Validate paths before sqlite can follow a database/sidecar symlink.
        used = self.storage_bytes()
        if not self.path.exists() and used + 16384 > self.budget_bytes:
            raise StorageBudgetExceeded("Shared memory storage is already full.")
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA busy_timeout=5000")
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("PRAGMA journal_mode=DELETE")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            db.close()
            raise ValueError("Memory requires DELETE journal mode for shared storage accounting.")
        return db

    @contextmanager
    def _read(self):
        if getattr(self._transaction, "db", None) is not None:
            yield self._transaction.db
            return
        db = self._connect()
        try:
            db.execute("BEGIN")
            yield db
        finally:
            if db.in_transaction:
                db.rollback()
            db.close()

    @contextmanager
    def _write(self):
        if getattr(self._transaction, "db", None) is not None:
            yield self._transaction.db
            return
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            # Conservative headroom: database + before-images + journal alignment.
            limit = (self.budget_bytes - self._other_bytes() - 16384) // (3 * page_size + 16)
            if limit < max(pages, 1) or self.storage_bytes() > self.budget_bytes:
                raise StorageBudgetExceeded("Shared memory budget has no safe write headroom; export or explicitly delete data.")
            db.execute(f"PRAGMA max_page_count={limit}")
            yield db
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            if self._other_bytes() + pages * (3 * page_size + 16) + 16384 > self.budget_bytes:
                raise StorageBudgetExceeded("Shared memory budget exhausted; no memories were evicted.")
            db.commit()
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise StorageBudgetExceeded("Memory budget or disk capacity exhausted; write rolled back.") from exc
            raise
        finally:
            if db.in_transaction:
                db.rollback()
            db.close()

    @contextmanager
    def atomic(self):
        """Compose policy operations in one quota-checked transaction; no nested commit."""
        if getattr(self._transaction, "db", None) is not None:
            raise ValueError("Nested memory batch")
        with self._write() as db:
            self._transaction.db = db
            try:
                yield db
            finally:
                self._transaction.db = None

    def _row(self, db, memory_id: int, now: datetime):
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("Memory ID must be a positive integer.")
        row = db.execute("SELECT * FROM memories WHERE id=? AND (expires_at IS NULL OR expires_at>?)",
                         (memory_id, stamp(now))).fetchone()
        if row is None:
            raise KeyError("Memory not found or expired.")
        if stamp(now) < row["last_seen_at"]:
            raise ValueError("Memory clock moved backwards.")
        return row

    def _memory(self, db, row) -> Memory:
        events = db.execute("SELECT * FROM evidence WHERE memory_id=? ORDER BY timestamp, id", (row["id"],))
        evidence = tuple(Evidence(e["id"], e["kind"], datetime.fromisoformat(e["timestamp"]),
                                  e["context_id"], e["text"], bool(e["qualifies"]), json.loads(e["details"]))
                         for e in events)
        return Memory(row["id"], row["text"], row["category"], row["level"],
                      datetime.fromisoformat(row["created_at"]), datetime.fromisoformat(row["updated_at"]),
                      datetime.fromisoformat(row["last_seen_at"]),
                      datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
                      row["activity"], row["revision"], row["fact_key"], evidence)

    def _event(self, db, memory_id, kind, now, context_id, text, *, qualifies=False, details=None):
        db.execute("""INSERT OR IGNORE INTO evidence
            (memory_id,kind,timestamp,day,context_id,text,qualifies,details) VALUES(?,?,?,?,?,?,?,?)""",
            (memory_id, kind, stamp(now), now.date().isoformat(), context_id, text,
             int(qualifies), json.dumps(details or {}, ensure_ascii=False)))

    def _expiry(self, level: int, now: datetime):
        return stamp(now + TTL[level]) if level in TTL else None

    def _expire(self, db, now: datetime) -> list[int]:
        ids = [r[0] for r in db.execute("SELECT id FROM memories WHERE level<=3 AND expires_at<=?", (stamp(now),))]
        db.execute("DELETE FROM memories WHERE level<=3 AND expires_at<=?", (stamp(now),))
        return ids

    def _match(self, db, text, category, fact_key, now):
        semantic_id, value = semantic_fact(text, category)
        identity = "key:" + fact_key if fact_key else semantic_id
        alias = db.execute("""SELECT m.* FROM aliases a JOIN memories m ON m.id=a.memory_id
            WHERE a.category=? AND a.normalized=?""", (category, normalize(text))).fetchone()
        slot = db.execute("""SELECT m.*, i.value AS matched_value FROM identities i
            JOIN memories m ON m.id=i.memory_id WHERE i.category=? AND i.identity=?""",
            (category, identity)).fetchone() if identity else None
        if alias and slot and alias["id"] != slot["id"]:
            raise MemoryConflict("Matching identities disagree; explicit correction or merge is required.")
        row = slot or alias
        if row:
            self._row(db, row["id"], now)
            if fact_key and row["fact_key"] != fact_key:
                raise MemoryConflict("An existing match has a different fact key.")
            if slot and slot["matched_value"] != value:
                raise MemoryConflict("Contradictory evidence requires an explicit correction.")
        return row, identity, value

    def _promote(self, db, row, now, ceiling=4):
        events = db.execute("SELECT timestamp FROM evidence WHERE memory_id=? AND qualifies=1 ORDER BY timestamp",
                            (row["id"],)).fetchall()
        level = row["level"]
        if events and row["activity"] not in {"paused", "discontinued"}:
            span = datetime.fromisoformat(events[-1][0]) - datetime.fromisoformat(events[0][0])
            if len(events) >= 2 and span >= timedelta(hours=12):
                level = max(level, 2)
            if len(events) >= 7 and span >= timedelta(days=14):
                level = max(level, 3)
            feedback = db.execute("""SELECT kind FROM evidence WHERE memory_id=?
                AND kind IN ('feedback_positive','feedback_negative') ORDER BY timestamp DESC,id DESC LIMIT 1""",
                (row["id"],)).fetchone()
            if len(events) >= 15 and span >= timedelta(days=60) and feedback and feedback[0] == "feedback_positive":
                level = max(level, 4)
        level = max(row["level"], min(level, ceiling))
        # No automatic path to L5, and existing L5 can never be downgraded here.
        if level != row["level"]:
            self._event(db, row["id"], "promotion", now, "system-promotion", row["text"],
                        details={"from": row["level"], "to": level})
        return level

    def _record(self, text, category, context_id, *, automatic, sensitivity,
                fact_key=None, target_level=1, confirm_sensitive=False, promotion_ceiling=4,
                classified_fact=False, protect_long_term=False):
        text = check_text(text, category, automatic=automatic, sensitivity=sensitivity,
                          confirm_sensitive=confirm_sensitive, classified_fact=classified_fact)
        context_id = opaque_id(context_id)
        if fact_key is not None:
            fact_key = opaque_id(fact_key)
        now = self._now()
        with self._write() as db:
            self._expire(db, now)
            row, identity, value = self._match(db, text, category, fact_key, now)
            if automatic and row is not None and row["level"] > 3 and (protect_long_term or promotion_ceiling == 3):
                raise MemoryConflict("Autonomous proposals cannot modify protected levels.")
            if protect_long_term and db.execute(
                """SELECT 1 FROM aliases WHERE normalized=? AND category<>? LIMIT 1""",
                (normalize(text), category),
            ).fetchone():
                raise MemoryConflict("An existing memory already classifies this fact.")
            if row is None:
                cursor = db.execute("""INSERT INTO memories
                    (text,category,normalized,identity,value,fact_key,level,created_at,updated_at,last_seen_at,expires_at,activity)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,'unknown')""",
                    (text, category, normalize(text), identity, value, fact_key, target_level,
                     stamp(now), stamp(now), stamp(now), self._expiry(target_level, now)))
                memory_id = cursor.lastrowid
            else:
                memory_id = row["id"]
            prior_context = db.execute("SELECT 1 FROM evidence WHERE memory_id=? AND context_id=? LIMIT 1",
                                       (memory_id, context_id)).fetchone()
            prior_day = db.execute("SELECT 1 FROM evidence WHERE memory_id=? AND day=? AND qualifies=1 LIMIT 1",
                                   (memory_id, now.date().isoformat())).fetchone()
            qualifies = not prior_context and not prior_day
            self._event(db, memory_id, "mention" if automatic else "remember", now, context_id, text,
                        qualifies=qualifies, details={"explicit": not automatic, "permanent_confirmation": target_level == 5})
            db.execute("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", (category, normalize(text), memory_id))
            if identity:
                db.execute("INSERT OR IGNORE INTO identities VALUES(?,?,?,?)", (category, identity, value, memory_id))
            row = db.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
            level = max(target_level, self._promote(db, row, now, promotion_ceiling))
            db.execute("UPDATE memories SET revision=revision+CASE WHEN level<>? THEN 1 ELSE 0 END,level=?,updated_at=?,last_seen_at=?,expires_at=? WHERE id=?",
                       (level, level, stamp(now), stamp(now), self._expiry(level, now), memory_id))
            return self._memory(db, self._row(db, memory_id, now))

    def observe(self, text: str, category: str, context_id: str, *, sensitivity="unknown", fact_key=None,
                promotion_ceiling=4, classified_fact=False, protect_long_term=False) -> Memory:
        """Caller must classify sensitivity; generic facts also require grounding.

        classified_fact is trusted Python attestation after proposal validation,
        never a model/request field. It cannot authorize unknown/sensitive data.
        """
        if type(promotion_ceiling) is not int or promotion_ceiling not in (3, 4):
            raise ValueError("Unsupported promotion ceiling")
        return self._record(text, category, context_id, automatic=True, sensitivity=sensitivity,
                            fact_key=fact_key, promotion_ceiling=promotion_ceiling,
                            classified_fact=classified_fact, protect_long_term=protect_long_term)

    def remember(self, text: str, category: str, context_id: str, *, permanent=False,
                 permanent_confirmed=False, sensitivity="unknown", confirm_sensitive=False, fact_key=None,
                 initial_level=4) -> Memory:
        """Trusted caller attests a user request. Permanent requires explicit confirmation."""
        if type(permanent) is not bool or type(permanent_confirmed) is not bool:
            raise ValueError("Permanent flags must be booleans.")
        if permanent and not permanent_confirmed:
            raise ValueError("L5 requires explicit permanent-remember confirmation.")
        if type(initial_level) is not int or initial_level not in range(1, 5):
            raise ValueError("Initial memory level must be 1 through 4; L5 requires permanent confirmation.")
        return self._record(text, category, context_id, automatic=False, sensitivity=sensitivity,
                            target_level=5 if permanent else initial_level, fact_key=fact_key,
                            confirm_sensitive=confirm_sensitive)

    def get(self, memory_id: int) -> Memory | None:
        now = self._now()
        with self._read() as db:
            try:
                row = self._row(db, memory_id, now)
            except KeyError:
                return None
            return self._memory(db, row)

    def list(self) -> list[Memory]:
        now = self._now()
        with self._read() as db:
            rows = db.execute("SELECT * FROM memories WHERE expires_at IS NULL OR expires_at>? ORDER BY id", (stamp(now),)).fetchall()
            return [self._memory(db, row) for row in rows]

    def recall(self, query: str, *, limit: int = 3, related_identities: tuple[str, ...] = (),
               categories: tuple[str, ...] = (), phrases: tuple[str, ...] = ()) -> list[MemorySummary]:
        """Return only relevant live facts, never full histories or unlimited results."""
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("Recall limit must be between 1 and 10.")
        if not isinstance(categories, tuple) or len(categories) > 7 or any(value not in {"interest", "preference", "project", "goal", "fact", "other"} for value in categories):
            raise ValueError("Invalid retrieval categories.")
        if (not isinstance(related_identities, tuple) or len(related_identities) > 64
                or any(not isinstance(value, str) or not 1 <= len(value) <= 128 for value in related_identities)):
            raise ValueError("Invalid related memory identities.")
        ignored = {"what", "which", "where", "when", "about", "think", "tell", "please", "with", "that",
                   "this", "have", "does", "your", "you", "remember", "could", "would", "should", "help",
                   "like", "enjoy", "love", "interested", "working", "want", "more", "some", "know",
                   "am", "on", "my", "me", "do", "is", "it", "an", "at", "of", "to", "in", "as",
                   "we", "be", "no", "by", "or", "if", "up", "can", "all", "not", "any", "how",
                   "has", "are", "was", "for", "and", "its", "the", "our"}
        tokens = list(dict.fromkeys(word for word in re.findall(r"\w+", normalize(query))
                                   if 2 <= len(word) <= 64 and word not in ignored))[:6]
        if (not isinstance(phrases, tuple) or len(phrases) > 3
                or any(not isinstance(phrase, str)
                       or not re.fullmatch(r"[\w-]{3,40}(?: [\w-]{2,40}){0,2}", phrase)
                       for phrase in phrases)):
            raise ValueError("Invalid recall phrases.")
        phrases = tuple(phrase for phrase in phrases
                        if any(word not in ignored for word in phrase.split()))
        if not tokens and not related_identities and not categories and not phrases:
            return []
        parts = ["CASE WHEN instr(' '||normalized||' ',?)>0 THEN 4 ELSE 0 END" for _ in tokens]
        parameters = tuple(" " + word + " " for word in tokens)
        if phrases:
            # Keep each model-supplied phrase intact. A partial phrase match
            # is not evidence that the stored memory concerns its subject.
            parts.extend("CASE WHEN instr(' '||normalized||' ',?)>0 THEN 2 ELSE 0 END" for _ in phrases)
            parameters += tuple(" " + phrase + " " for phrase in phrases)
        if categories:
            parts.append("CASE WHEN category IN (" + ",".join("?" for _ in categories) + ") THEN 1 ELSE 0 END")
            parameters += categories
        if related_identities:
            parts.append("CASE WHEN category='preference' AND identity IN (" + ",".join("?" for _ in related_identities) + ") THEN 1 ELSE 0 END")
            parameters += related_identities
        score = "+".join(parts)
        with self._read() as db:
            rows = db.execute(f"""SELECT id,text,category,activity,revision,({score}) AS relevance FROM memories
                WHERE (expires_at IS NULL OR expires_at>?) AND ({score})>0
                ORDER BY relevance DESC,level DESC,last_seen_at DESC,id LIMIT ?""",
                (*parameters, stamp(self._now()), *parameters, limit)).fetchall()
            return [MemorySummary(row["id"], row["text"], row["category"], row["activity"], row["revision"]) for row in rows]

    def summaries(self, *, limit: int = 10) -> list[MemorySummary]:
        """Small user-requested memory listing, not general chat retrieval."""
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("Summary limit must be between 1 and 10.")
        with self._read() as db:
            rows = db.execute("""SELECT id,text,category,activity,revision FROM memories
                WHERE expires_at IS NULL OR expires_at>? ORDER BY level DESC,last_seen_at DESC,id LIMIT ?""",
                (stamp(self._now()), limit)).fetchall()
            return [MemorySummary(*tuple(row)) for row in rows]

    def browse(self, *, level=None, query="", offset=0, limit=25) -> dict:
        """Paginated management projection of the existing live database."""
        if level is not None and (type(level) is not int or level not in range(1, 6)):
            raise ValueError("Choose a memory level from 1 to 5.")
        if not isinstance(query, str) or len(query) > 200 or type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or offset < 0:
            raise ValueError("Invalid memory search or pagination.")
        now = stamp(self._now())
        where, params = "(expires_at IS NULL OR expires_at>?)", [now]
        if level is not None:
            where += " AND level=?"
            params.append(level)
        if query.strip():
            where += " AND instr(normalized,?)>0"
            params.append(normalize(query))
        with self._read() as db:
            total = db.execute("SELECT count(*) FROM memories WHERE " + where, params).fetchone()[0]
            rows = db.execute("SELECT id,text,category,level,activity,revision,created_at,updated_at,last_seen_at,expires_at FROM memories WHERE " +
                              where + " ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
            counts = {str(i): 0 for i in range(1, 6)}
            for row in db.execute("SELECT level,count(*) FROM memories WHERE expires_at IS NULL OR expires_at>? GROUP BY level", (now,)):
                counts[str(row[0])] = row[1]
            return {"items": [dict(row) for row in rows], "total": total, "counts": counts, "offset": offset, "limit": limit}

    def set_level(self, memory_id, level, context_id, *, permanent_confirmed=False) -> Memory:
        if type(level) is not int or level not in range(1, 6):
            raise ValueError("Choose a memory level from 1 to 5.")
        context_id = opaque_id(context_id)
        now = self._now()
        with self._write() as db:
            row = self._row(db, memory_id, now)
            if (level == 5 or row["level"] == 5) and permanent_confirmed is not True:
                raise ValueError("Explicit confirmation is required for permanent-memory level changes.")
            if level < row["level"]:
                db.execute("UPDATE evidence SET qualifies=0 WHERE memory_id=?", (memory_id,))
            self._event(db, memory_id, "manual_level", now, context_id, row["text"],
                        details={"from": row["level"], "to": level, "reason": "Explicit user selection in memory management",
                                 "permanent_confirmation": permanent_confirmed is True})
            db.execute("UPDATE memories SET level=?,expires_at=?,updated_at=?,revision=revision+1 WHERE id=?",
                       (level, self._expiry(level, now), stamp(now), memory_id))
            return self._memory(db, self._row(db, memory_id, now))

    def export_chunks(self):
        """Stream a consistent JSON snapshot without copying the memory database.

        StreamingResponse may resume the generator on another worker thread;
        accesses remain sequential, so this dedicated read-only connection opts
        out of SQLite's thread-affinity check. No write connection is shared.
        """
        self.storage_bytes()  # reject symlinks before opening the file
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN")
            now = self._now()
            yield '{"schema_version":1,"exported_at":' + json.dumps(stamp(now)) + ',"memories":['
            first = True
            for row in db.execute("SELECT * FROM memories WHERE expires_at IS NULL OR expires_at>? ORDER BY id", (stamp(now),)):
                if not first:
                    yield ","
                first = False
                yield json.dumps(asdict(self._memory(db, row)), ensure_ascii=False,
                                 default=lambda value: stamp(value) if isinstance(value, datetime) else value)
            yield "]}"
        finally:
            if db.in_transaction:
                db.rollback()
            db.close()

    def expire(self) -> list[int]:
        with self._write() as db:
            return self._expire(db, self._now())

    def set_activity(self, memory_id: int, activity: str, context_id: str) -> Memory:
        if activity not in ACTIVITIES:
            raise ValueError("Unsupported activity state.")
        context_id = opaque_id(context_id)
        now = self._now()
        with self._write() as db:
            row = self._row(db, memory_id, now)
            self._event(db, memory_id, "activity", now, context_id, row["text"],
                        details={"from": row["activity"], "to": activity})
            db.execute("UPDATE memories SET activity=?,updated_at=?,last_seen_at=?,expires_at=?,revision=revision+1 WHERE id=?",
                       (activity, stamp(now), stamp(now), self._expiry(row["level"], now), memory_id))
            return self._memory(db, self._row(db, memory_id, now))

    def feedback(self, memory_id: int, positive: bool, context_id: str) -> Memory:
        if type(positive) is not bool:
            raise ValueError("Feedback must be a boolean from explicit user feedback.")
        now = self._now()
        context_id = opaque_id(context_id)
        with self._write() as db:
            row = self._row(db, memory_id, now)
            self._event(db, memory_id, "feedback_positive" if positive else "feedback_negative", now,
                        context_id, row["text"])
            # Feedback alone is not another recurrence; evaluate it on the next observation.
            db.execute("UPDATE memories SET updated_at=? WHERE id=?", (stamp(now), memory_id))
            return self._memory(db, self._row(db, memory_id, now))

    def correct(self, memory_id: int, text: str, context_id: str, *, sensitivity="unknown",
                confirm_sensitive=False) -> Memory:
        context_id = opaque_id(context_id)
        now = self._now()
        with self._write() as db:
            self._expire(db, now)
            row = self._row(db, memory_id, now)
            text = check_text(text, row["category"], automatic=False, sensitivity=sensitivity,
                              confirm_sensitive=confirm_sensitive)
            identity, value = semantic_fact(text, row["category"])
            if row["fact_key"]:
                identity = "key:" + row["fact_key"]
            duplicate = db.execute("SELECT memory_id FROM aliases WHERE category=? AND normalized=?",
                                   (row["category"], normalize(text))).fetchone()
            slot = db.execute("SELECT memory_id FROM identities WHERE category=? AND identity=?",
                              (row["category"], identity)).fetchone() if identity else None
            if any(item and item[0] != memory_id for item in (duplicate, slot)):
                raise MemoryConflict("Correction matches another memory; explicitly merge or delete it first.")
            # Old evidence remains auditable, but cannot establish recurrence for a corrected fact.
            db.execute("UPDATE evidence SET qualifies=0 WHERE memory_id=?", (memory_id,))
            self._event(db, memory_id, "correction", now, context_id, text,
                        qualifies=True, details={"previous_text": row["text"], "previous_revision": row["revision"]})
            db.execute("DELETE FROM aliases WHERE memory_id=?", (memory_id,))
            db.execute("DELETE FROM identities WHERE memory_id=?", (memory_id,))
            db.execute("INSERT INTO aliases VALUES(?,?,?)", (row["category"], normalize(text), memory_id))
            if identity:
                db.execute("INSERT INTO identities VALUES(?,?,?,?)", (row["category"], identity, value, memory_id))
            db.execute("""UPDATE memories SET text=?,normalized=?,identity=?,value=?,revision=revision+1,
                updated_at=?,last_seen_at=?,expires_at=? WHERE id=?""",
                (text, normalize(text), identity, value, stamp(now), stamp(now), self._expiry(row["level"], now), memory_id))
            return self._memory(db, self._row(db, memory_id, now))

    def merge(self, source_id: int, target_id: int, *, confirmed_equivalent: bool, context_id: str) -> Memory:
        """Explicit equivalence for wording outside the narrow deterministic matcher."""
        if confirmed_equivalent is not True or source_id == target_id:
            raise ValueError("Distinct memories and explicit equivalence confirmation are required.")
        context_id = opaque_id(context_id)
        now = self._now()
        with self._write() as db:
            source, target = self._row(db, source_id, now), self._row(db, target_id, now)
            if source["category"] != target["category"] or source["fact_key"] != target["fact_key"]:
                raise MemoryConflict("Different categories or fact keys cannot be merged.")
            if source["identity"] and source["identity"] == target["identity"] and source["value"] != target["value"]:
                raise MemoryConflict("Contradictions cannot be merged as equivalent.")
            # Preserve history, but recompute recurrence after combining conversations.
            db.execute("UPDATE aliases SET memory_id=? WHERE memory_id=?", (target_id, source_id))
            db.execute("UPDATE identities SET memory_id=? WHERE memory_id=?", (target_id, source_id))
            events = db.execute("SELECT * FROM evidence WHERE memory_id IN (?,?) ORDER BY timestamp,id",
                                (source_id, target_id)).fetchall()
            db.execute("DELETE FROM evidence WHERE memory_id IN (?,?)", (source_id, target_id))
            contexts, days, mentions = set(), set(), set()
            for e in events:
                mention = (e["context_id"], e["day"])
                qualifies = bool(e["qualifies"]) and e["context_id"] not in contexts and e["day"] not in days
                if e["kind"] == "mention" and mention in mentions:
                    continue
                self._event(db, target_id, e["kind"], datetime.fromisoformat(e["timestamp"]), e["context_id"],
                            e["text"], qualifies=qualifies, details=json.loads(e["details"]))
                contexts.add(e["context_id"])
                if qualifies:
                    days.add(e["day"])
                if e["kind"] == "mention":
                    mentions.add(mention)
            level = max(source["level"], target["level"])
            last_seen = max(source["last_seen_at"], target["last_seen_at"])
            activity = target["activity"] if source["activity"] == target["activity"] else "unknown"
            self._event(db, target_id, "merge", now, context_id, target["text"], details={"source_id": source_id})
            db.execute("""UPDATE memories SET level=?,activity=?,created_at=?,last_seen_at=?,updated_at=?,
                expires_at=?,revision=revision+1 WHERE id=?""",
                (level, activity, min(source["created_at"], target["created_at"]), last_seen, stamp(now),
                 self._expiry(level, datetime.fromisoformat(last_seen)), target_id))
            db.execute("DELETE FROM memories WHERE id=?", (source_id,))
            return self._memory(db, self._row(db, target_id, now))

    def delete(self, memory_id: int) -> bool:
        """Explicit deletion is allowed even for L5 and cascades to all evidence/aliases."""
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("Memory ID must be a positive integer.")
        with self._write() as db:
            return db.execute("DELETE FROM memories WHERE id=?", (memory_id,)).rowcount > 0

    def reset(self) -> int:
        """Explicit complete memory reset, including user-confirmed L5 memories."""
        with self._write() as db:
            count = db.execute("SELECT count(*) FROM memories").fetchone()[0]
            db.execute("DELETE FROM memories")
            for row in db.execute("SELECT filename FROM exports"):
                name = row[0]
                if Path(name).name != name or not name.endswith(".json"):
                    raise ValueError("Invalid registered export path.")
                (self.directory / name).unlink(missing_ok=True)
            db.execute("DELETE FROM exports")
            return count

    def export_json(self) -> str:
        payload = {"schema_version": 1, "exported_at": stamp(self._now()),
                   "memories": [asdict(memory) for memory in self.list()]}
        return json.dumps(payload, ensure_ascii=False, indent=2,
                          default=lambda value: stamp(value) if isinstance(value, datetime) else value)

    def export_file(self, filename: str = "memory-export.json") -> Path:
        """Write an export inside the shared budget, atomically, without overwriting other data."""
        if Path(filename).name != filename or not filename.endswith(".json"):
            raise ValueError("Use a simple JSON filename inside the memory directory.")
        no_credentials(filename)
        data = self.export_json().encode("utf-8")
        destination = self.directory / filename
        created = False
        try:
            with self._write() as db:
                if destination.exists():
                    raise FileExistsError("Choose a new export filename or explicitly remove the old export.")
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                size = db.execute("PRAGMA page_size").fetchone()[0]
                if self._other_bytes() + len(data) + pages * (3 * size + 16) + 16384 > self.budget_bytes:
                    raise StorageBudgetExceeded("Export would exceed the shared memory budget.")
                with destination.open("xb") as file:
                    created = True
                    file.write(data)
                db.execute("INSERT INTO exports VALUES(?)", (filename,))
        except Exception:
            if created:
                destination.unlink(missing_ok=True)
            raise
        return destination
