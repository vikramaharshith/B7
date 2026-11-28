# B7 memory: Phase 1

This is a standalone Python standard-library module. It imports neither FastAPI,
Groq, personality code nor Android code. Chat-specific extraction and command
translation now live separately in `app/chat_memory.py`; that adapter reuses this
engine. No raw transcript storage, background thread or proactive notification is added.

## Basic use

Run from `backend`:

```python
from app.memory import MemoryStore, MemoryCommands

store = MemoryStore(".memory-data")
memory = store.observe(
    "I enjoy astronomy", "interest", "chat-session-one",
    sensitivity="non_sensitive",
)
store.set_activity(memory.id, "active", "explicit-status-session")
print(store.get(memory.id))
print(store.export_json())
```

Use stable, opaque conversation IDs starting with a letter (up to 128 characters).
Do not use a new context ID for each message, personal identifiers as IDs, or raw
conversation transcripts as memory text. All clocks and stored timestamps are UTC;
a timezone-aware clock can be injected for deterministic tests.

## Retention and promotion

| Level | Retention | Entry rule |
|---|---|---|
| L1 | 24 hours since last accepted mention or explicit activity change | First automatic observation |
| L2 | 7 days since last accepted mention or explicit activity change | 2 qualifying days/contexts, at least 12 hours apart |
| L3 | 90 days of inactivity | 7 qualifying days/contexts spanning at least 14 days |
| L4 | Indefinite | Explicit `remember`, or 15 qualifying days/contexts spanning 60 days plus latest explicit positive relevance feedback |
| L5 | Indefinite; no automatic deletion or downgrade | Explicit permanent request **and** confirmation only |

`remember(..., initial_level=1)` allows a trusted caller to classify an explicit
save conservatively while retaining recurrence/evidence rules and protecting
existing higher levels. The compatible engine default remains L4; chat selects
L1 for simple interests/preferences. Values 1-4 are accepted; L5 still requires
the separate permanent request and confirmation. `MemoryCommands.prepare` carries
the same optional `initial_level` through confirmation. Unresolved standalone
pronouns are rejected before storage or correction.

Only the first independent observation per UTC day can qualify. A conversation
already present in the evidence can never supply another qualifying recurrence,
even if it spans multiple days. Same-day repetitions do not count, including
repetitions from different conversations. Mentions still refresh inactivity TTLs.
Feedback is separate evidence, not another recurrence. Ordinary automatic promotion
stops at L4; no repetition threshold produces L5. There is no automatic downgrade.

`active`, `paused`, `discontinued`, and `unknown` are separate activity states.
Changing a state never changes importance. Paused/discontinued topics are not
automatically promoted or restarted on remention. Silence never implies dislike.

Reads immediately exclude expired memories. `expire()` physically removes expired
L1-L3 rows and their evidence/aliases; observations and corrections also run that
cleanup transactionally. Call `expire()` periodically from the eventual host if
timely on-disk cleanup is required while the engine is otherwise idle. L4/L5 never
expire. No scheduler or host integration is included in this phase.

## Matching and contradictions

Matching uses case/spacing/Unicode normalization and a deliberately narrow grammar
for single-clause interests: for example, "I enjoy astronomy" and "I like astronomy"
match. Polarity is retained: "I dislike astronomy" raises `MemoryConflict` instead
of being merged. Similar spellings, compound assertions, and unknown paraphrases
are not guessed. No embeddings, model calls, or fuzzy string threshold are used.

For structured facts, supply a stable `fact_key`, such as `preferred-editor`.
Different values for that key require an explicit correction. Do not silently
change keys to bypass a conflict. `correct(id, text, context_id)` preserves the ID,
importance and creation time, records the previous text, increments its revision,
and resets qualifying recurrence for the corrected assertion. Corrections cannot
overwrite another existing memory.

For other paraphrases, `merge(source_id, target_id, confirmed_equivalent=True,
context_id=...)` requires an equivalence decision from the trusted caller or user.
Categories/fact keys must agree. It preserves the strongest level (including L5),
evidence, aliases and semantic identities, and recomputes recurrence without double
counting overlapping days/conversations. Conflicting activity states become unknown.

## Explicit commands and cancellation

```python
commands = MemoryCommands(store)
pending = commands.prepare(
    "always remember this: Build a telescope", "user-command-session", category="project"
)
# Present the concrete action to the user in the eventual UI, then either:
memory = commands.confirm(pending.id, "user-command-session")  # L5
# or commands.cancel(pending.id, "user-command-session") before confirmation
```

Supported command grammar:

- `remember this: TEXT` (L4)
- `always remember this: TEXT` (L5 only after confirmation)
- `forget ID`
- `correct ID: NEW TEXT`
- `pause ID`, `resume ID`, `discontinue ID`, `cancel project ID`
- `reset memory`
- `cancel` (cancels all pending commands in that conversation)

Preparation makes no database changes. Pending commands are one-shot, limited to
32 in RAM, expire after 10 minutes, and can only be confirmed/cancelled in their
original context. The direct `remember`, `correct`, `delete` and `reset` methods
are trusted-caller primitives: calling them attests an explicit user decision.
Direct permanent remembering requires both `permanent=True` and
`permanent_confirmed=True`. This module is not an authorization system; a future
API must authenticate users and isolate their stores rather than exposing these
methods or confirmation tokens publicly.

## Privacy

Automatic observation defaults to `sensitivity="unknown"` and refuses storage.
The caller must positively classify it as non-sensitive; only interests, projects,
preferences and goals are automatically eligible. Automatic facts and sensitive
categories are refused. Defense-in-depth text guards reject recognized secret/key,
credential, contact, medical, financial, location and other sensitive patterns.
Credential guards apply even to explicit remembering/corrections and metadata.
Sensitive explicit memories additionally require `confirm_sensitive=True` from a
separate user decision. There is no automatic sensitivity classifier here: the
pattern guard is not a complete semantic detector, and a future trusted extractor
must classify conservatively instead of blindly labeling input non-sensitive.

Evidence stores only accepted memory assertions and changes, not raw chat logs.
Deleting a memory cascades to its evidence, normalized aliases and semantic keys.
SQLite secure deletion and full auto-vacuum are enabled. This does not erase copies
already exported, copied or backed up outside this module.

## Shared storage and exports

The default hard cap is **1,000,000,000 bytes (1 GB)** across every file in the
dedicated directory, including SQLite and its journal, evidence and JSON snapshots.
Smaller caps are supported for tests. SQLite transactions serialize writes across
instances, which must all use the same cap. A conservative reservation for rollback
journals/alignment means not all 1 GB can be filled with live database pages.
`PRAGMA max_page_count` constrains database growth before commit; failed writes
roll back. There is no capacity eviction: in particular L5 is never silently removed.

An optional `budget_directory` accounts across multiple isolated subdirectories;
the chat adapter uses it with a cross-process SQLite coordinator to share one cap.
It does not change standalone defaults or importance/retention rules.
`recall(query, limit=3)` provides bounded keyword-relevant summaries without evidence
or internal timestamps; `summaries(limit=10)` serves explicit user memory listings.
`browse(level=1, query="...", offset=0, limit=25)` returns management pages and
live counts without loading every evidence history. `set_level(id, level, context)`
records an explicit user selection; entering/leaving L5 requires
`permanent_confirmed=True`. Manual demotion discards stale qualifying recurrence,
not audit history. Text, activity, and importance changes advance the revision so
management clients can reject stale edits. `export_chunks()` streams the same
live-memory JSON schema through a dedicated read-only snapshot without creating
a duplicate database or stored export file.

Other components sharing this directory must coordinate their writes through this
budget policy. Uncoordinated external writers can fill any filesystem; they cannot
be prevented by SQLite. Their files are counted, and further writes are refused.
Read-only retrieval and string export remain available to recover data. Symbolic
links are rejected. Do not put API key files or unrelated application secrets in
this directory.

`export_json()` returns a consistent live-memory JSON snapshot including evidence.
`export_file("snapshot.json")` creates a new JSON snapshot inside the shared budget;
it refuses overwrites/path escapes and cleans up failed exports. Exported snapshots
are separate copies, not live memory; individual forgetting and expiration do not rewrite them.
`delete(id)` explicitly removes one memory, including L5 when requested.
`reset()` explicitly removes all levels, evidence, identities, aliases, and registered
JSON snapshots, while retaining the empty schema/cap policy and unrelated files.
It does not delete user copies outside this directory. Monotonic IDs are retained
so old IDs cannot accidentally refer to a newly created memory after reset.

## Tests

From `backend`: `python -m pytest tests/test_memory.py -q`.
Run all backend regressions with `python -m pytest -q`.
