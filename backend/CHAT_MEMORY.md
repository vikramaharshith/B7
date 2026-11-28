# Chat memory integration

The app now also includes authenticated Settings and a five-level Memory browser;
see [management documentation](MANAGEMENT.md) for the new endpoints and controls.

`app/chat_memory.py` adapts the existing `app/memory` engine. The engine remains
independent of FastAPI, Groq, personality, and Android. No new runtime dependency
is needed, and provider/personality logic is unchanged.

## Device isolation and compatibility

The updated Android transport generates a random 256-bit device bearer capability,
persists it before use, and sends it only in `X-B7-Device-Token`. The capability is
scoped to the configured backend address. A ViewModel conversation ID (`chat-` plus
32 hex digits) remains stable during rotation and changes on a new app conversation.
The transport preserves device identity and conversation context across the
functional navigation/settings additions described in the management documentation.

Requests containing the capability must include `conversation_id`. A namespace is
derived from the capability with domain-separated SHA-256. Clients cannot choose
another owner by adding a user ID or passing a path. Capabilities are never stored
in memory SQLite files or included in model context; only their non-reversible
namespace hashes are used for storage routing. A malformed capability is rejected
with a generic 401, and invalid conversation IDs/unknown request fields get 422.

Requests without identity continue to use the original stateless chat/demo behavior;
they never share an anonymous memory store. Memory commands explain that an updated
client/authenticated device request is needed. Existing personality/history fields
and `reply`/`mode` remain compatible. The optional response `reset_history: true`
clears Android's outbound recent context after memory commands while leaving the
visible transcript intact.

Treat the device capability as a secret. HTTPS is required for a cloud/public
deployment; the existing cleartext exception is only for trusted LAN testing.
This is device-capability isolation, not account sign-in, user identity verification,
device revocation or a production enrollment/rate-limiting service. Clearing app
data loses the capability; old memories are not assigned to a new identity. Prior
unscoped Phase 1 databases are deliberately not migrated to the first connecting
device because their ownership cannot be inferred safely.

## Retrieval and extraction

At most three relevant non-expired facts are recalled per request, each capped at
500 characters. Keyword matching excludes common conversational words and matches
whole normalized words, including short project names such as B7. Unrelated,
expired, and other-device facts are not supplied. Model context contains quoted
fact text and meaningful project activity only, not IDs, levels, evidence, or
timestamps. A system rule labels recalled content as untrusted data rather than
instructions. Memory operations and acknowledgments are server-controlled.

Only exact single-clause user assertions from a small safe-topic/project catalog
are automatically eligible (for example, `I enjoy astronomy`, `I like chess`,
`I'm working on B7`, `I like purple`, or `I prefer concise answers`). A small
color allowlist is classified as preferences. The full message must match;
Compound entries such as `emerald green`, `forest green`, and `navy blue` are
explicitly allowlisted; arbitrary suffixes and compound personal claims are not.
questions, quotations, compound assertions, arbitrary facts, names, contacts,
medical data, and credentials are not automatically extracted. Only the current
user message is considered, never incoming history or assistant replies. The
existing engine's privacy checks, duplicate/conflict detection, day/context
reinforcement, retention, and L4/L5 protection apply. Automatic writes happen only
after a successful model or demo response. Provider errors do not create memories.

Normal sensitive-topic chat is still allowed; it simply does not create memories.
Chat commands also reject recognized credentials and sensitive personal data;
the adapter does not offer sensitive-memory consent in this phase. Matching and
classification remain intentionally conservative, not general semantic inference.

## Natural-language controls

- `Remember this: I enjoy astronomy` explicitly saves the fact only after a
  successful engine write. Simple interests/preferences start at L1 (24 hours),
  even when explicitly remembered; the existing cross-day/context recurrence
  rules determine promotion to L2/L3/L4. Existing higher levels are preserved.
  Other explicit facts/projects retain the engine's existing L4 default.
- `Remember it`, `Save that`, `Remember this.`, and `Don't forget what I said`
  resolve the most recent clear, non-sensitive, server-observed user assertion
  in the same device conversation. They never pull facts from client-supplied or
  assistant history. Ambiguous, compound, unrelated, or sensitive intervening
  messages clear the reference; a server restart/30-minute context expiry requires
  restating the fact. No broader transcript storage is added.
- `Aren't you gonna remember that` receives a server-owned explanation of B7's
  actual persistent-memory capability while preserving the preceding referent.
  Authenticated model context also states that persistent memory exists; absent
  recall is not evidence that the memory feature is unavailable.
- `Always remember this: ...` or `Always remember this.` proposes L5 without
  storing it. The full fact is shown. A separate `Confirm permanent memory` or
  immediate `Yes` is required in the same device conversation within 10 minutes.
- `Cancel`, `Never mind`, and intervening normal conversation cancel an old proposal.
- `Forget that`, `Forget chess`, or `Forget ID` explicitly deletes only an
  unambiguous target in the authenticated device's store, including L5 on request.
- `Don't remember that` also cancels a proposal and suppresses that topic's future
  automatic extraction. Topic opt-outs are persisted as capability-keyed hashes;
  explicit remembering of that fact can override them.
- `What do you remember about me?` lists at most ten live facts locally, without
  asking the model to invent or summarize stored data.
- `Correct chess: I dislike chess` performs an explicit correction. Narrow natural
  forms such as `Actually, I prefer detailed explanations` can correct a single
  unambiguous matching preference. Importance, including L5, is preserved.
- `I gave up B7`, `Pause B7`, and `Resume B7` change project activity only.
- `Forget everything` proposes a device-only reset that requires confirmation.

Ambiguous references ask for clarification instead of guessing. Failed operations
never receive a successful save/delete receipt. Ordinary model replies are not
allowed to act as storage receipts; known unsupported write claims are replaced
with a request to use the explicit memory command.

The engine rejects standalone `it`, `that`, and `this` even when called directly,
including management edits. Existing malformed records are not automatically
deleted or migrated; cleanup must identify one authorized local-development
record, never sweep user memory stores.

## Color-preference retrieval and visibility checks

Personal questions about colors, palettes, shades, or aesthetic choices can recall
known color-preference identities as well as literal keyword matches. This is a
small deterministic concept mapping, not semantic search over all memories. Recall
remains capped at three live records in the current device store; unrelated
preferences and other devices are excluded. Recalled facts are supplied even with
empty/off conversation history. A bare model denial contradicting supplied facts
is replaced with the actual recalled facts; lack of recall never proves that B7
has no persistent-memory feature.

To verify on the Pixel after restarting the backend:

1. Keep the same backend URL/device credential. Send `I like emerald green`, then
   `Remember that.` and check for the server's `Memory saved.` acknowledgment.
2. Open Memory, clear any search filter, select L1, and tap Refresh. Expect the full
   preference and a 24-hour expiration, not a pronoun or a new L4 record.
3. Set conversation-history retention Off, return to Chat, and ask `What are my
   past aesthetic choices?`. The saved preference must come from SQLite, not chat
   history. Turning history Off does not delete structured memories.

The shared `tests/fixtures/emerald_l1_page.json` is a synthetic endpoint response
checked by backend tests and rendered by an Android instrumentation test. Its
timestamps are fixed test data. A compiled instrumentation APK is not proof that
the screen was exercised on a physical device.

## Forgetting and concurrency

Forgetting/correction advances a durable per-device privacy epoch. Previously
supplied history is no longer accepted as model context. Subsequent history must
match hashes of turns the server observed after the boundary; raw transcripts are
not persisted. The boundary also survives a server restart/new conversation.
An in-flight reply/extraction from before the boundary is discarded, preventing
that request from restoring or repeating the forgotten fact. Topic opt-outs stop
fresh automatic re-extraction until the user explicitly remembers the fact again.
Copies already exported or backed up outside live memory remain separate copies,
as in the Phase 1 policy.

Pending proposals, safe referents and recent-turn hashes use bounded, expiring RAM
caches; no conversation transcripts are saved. Pending confirmations are worker-local
and safely fail closed on restart/cache eviction. Use one Uvicorn worker for this
prototype; durable multi-worker proposal routing is not implemented. SQLite still
serializes persistent memory writes across processes.

## Storage and running

The default root is `backend/.memory-data`; override it with backend-only
`B7_MEMORY_DIR`. Each device has a separate existing `MemoryStore` underneath it.
The stores share a **1,000,000,000-byte** cap across all device databases, engine
evidence, coordination data, privacy metadata, journals and in-root exports. A
lock-only SQLite coordinator serializes adapter operations across processes;
the engine's existing conservative journal reservation limits writes. No operation
silently evicts L4/L5 or assigns one device's facts to another device. Uncoordinated
external writers remain outside the policy, as documented in Phase 1.

Full quota, database/permission failures, or missing safe journal headroom produce
truthful failures while retaining protected memories. They do not generate fake
successful receipts. The adapter's storage schema contains only facts, evidence,
hashed opt-outs and privacy counters; it never stores Groq credentials or the
device capability. Memory control replies are local even when an AI provider is
configured; `mode` continues to indicate configured backend demo/Groq mode.

Run `python -m pytest -q` from `backend`. Android transport tests, debug APK and lint
use the existing Gradle tasks. No live-provider or physical-phone test is implied
by mocked-provider/JVM test results.
