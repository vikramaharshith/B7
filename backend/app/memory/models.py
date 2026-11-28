from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Evidence:
    id: int
    kind: str
    timestamp: datetime
    context_id: str
    text: str
    qualifies: bool
    details: dict


@dataclass(frozen=True)
class Memory:
    id: int
    text: str
    category: str
    level: int
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime
    expires_at: datetime | None
    activity: str
    revision: int
    fact_key: str | None
    evidence: tuple[Evidence, ...]

    @property
    def meaningful_recurrences(self) -> int:
        return sum(item.qualifies for item in self.evidence)


@dataclass(frozen=True)
class MemorySummary:
    """Bounded retrieval projection; deliberately excludes evidence and timestamps."""
    id: int
    text: str
    category: str
    activity: str
    revision: int
