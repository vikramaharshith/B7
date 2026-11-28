# Persistent memory audit and Pixel proof

## Actual data path

`MainActivity` configures `ChatState` with `b7_prefs`. Both chat and management call
`DeviceIdentity.getOrCreate` with the normalized backend URL and the same preferences.
The native chat cannot now silently fall back to anonymous requests. Chat carries
the capability in `X-B7-Device-Token`; management carries the same secret in Bearer
authorization. A different URL intentionally selects a different capability.

FastAPI uses one `app.state.memory` (`ChatMemory`) for both paths. It derives the
device namespace from the secret and opens the existing per-device
`memory.sqlite3`. `B7_MEMORY_DIR` is the shared root; relative values now resolve
against `backend`, independent of the launcher directory. Absolute overrides retain
their meaning. Do not change the override to an empty/new directory and expect
old records to appear; no databases are migrated, reset, or merged by this audit.

The adapter resolves safe server-observed context, applies privacy/opt-out rules,
and delegates writes to `MemoryCommands` / `MemoryStore`. `_write` commits before
returning. Successful save/correction acknowledgments now require an independent
read-back and return `memory_write: {id, level}`. Native chat rejects known save
acknowledgments without that receipt and adds a backend-verified level label.
The model's text is not itself proof of storage. A failed opt-out update or
post-write operation can still return an error after a record committed; retry
deduplicates instead of claiming that an error proves no write occurred.

Retrieval queries the same store independently of conversation history and remains
bounded to three live relevant records. Memory browser requests use
`/device/register`, `/memory/search`, and `/memory/storage`; `applyPage` consumes
the returned items/counts. Search, selected level, and pagination can filter the
view. Metadata logs distinguish server-returned rows, native-received rows, and
composition of the memory list; composition is not proof every row was scrolled
into view. The existing Compose tests cover fixture rendering, not a live Pixel.

## Confirmed weaknesses repaired

- The native state allowed unconfigured identity to become anonymous chat.
- Save receipts were text-only; Android could accept an old/unverified backend's
  acknowledgment. Read-back receipts now distinguish committed writes.
- Relative root paths depended on the server launch directory.
- Automatic extraction is intentionally a narrow allowlist, not general AI memory.
  Explicit contextual extraction now also accepts clear single first-person
  statements across unrelated subjects. This broadening does not automatically
  store all chat. The existing privacy guard is heuristic, not a complete detector.
- Prior JVM tests used fake HTTP servers, while backend tests used TestClient.
  New JVM integration tests run the actual Kotlin clients against a separate
  Uvicorn process, real sockets, and temporary SQLite, including process restart.

There is no proof yet that one of these weaknesses caused the reported live Pixel
failure. The Pixel was disconnected during the audit. Public `/health` and OpenAPI
do not establish the phone's identity, deployed code revision, or database root.

## Retention and limits

L1 expires in 24 hours; L2 in seven days; L3 after 90 days of inactivity. L4 has no
automatic expiration. L5 requires a separate explicit permanent confirmation and
never receives automatic promotion/downgrade/deletion. Cross-day/context recurrence
rules, evidence, quota enforcement, revision checks, manual level confirmation,
corrections, export, and device-scoped deletion remain in the existing engine.
Simple interests/preferences and explicit first-person facts start at L1. Explicit
project saves retain the existing L4 policy. Generic factual retrieval is lexical;
there is no general semantic recall model. Contextual references and pending
confirmations remain process-local, bounded RAM: use one Uvicorn worker for this
prototype. A restart preserves saved facts but requires restating a pending referent
or permanent proposal. This is a documented limitation, not durable confirmation.

## Enable diagnostics for local proof

Stop the old Uvicorn process with Ctrl+C. In the same PowerShell terminal, retain
your existing Groq environment and use:

```powershell
cd C:\Users\siri8\Desktop\B7\B7\backend
$env:B7_ALLOW_INSECURE_MEMORY_HTTP="1"
$env:B7_MEMORY_DIAGNOSTICS="1"
# Default memory root is backend\.memory-data. If you already use an absolute
# B7_MEMORY_DIR, retain that exact value. Do not create a fresh root for this proof.
python -m uvicorn app.main:app --host 192.168.4.31 --port 8000 --no-proxy-headers --workers 1
```

Install the latest Android debug APK using Android Studio Run (no uninstall/clear
data). Keep URL `http://192.168.4.31:8000`. The updated APK is required for receipt
checks and native diagnostics; a backend-only restart cannot update old native code.

1. Set Awake. Say `My favorite snack is popcorn`, then `Remember that.`. The
   receipt must display **Saved to L1 (verified by backend)**. Merely seeing the
   model mention popcorn is not proof. This synthetic preference may be kept;
   the test does not require deleting existing records.
2. Inspect the backend console: `stage=committed saved=True` must occur. It logs
   no content, tokens, credentials, or database paths. In Android Studio Logcat,
   filter **B7Memory**. `chat_reply` shows code/database fingerprints, not the fact.
3. Open Memory, clear the search box, select L1, tap Refresh. Expect the exact fact.
   Backend logs `management_response` count; Logcat logs `management_received`
   and `memory_composed` counts. The database/code fingerprints must match the
   chat entry. A different database means different backend root/device identity;
   a different code value means a different running backend revision.
4. Set history retention Off. Fully close/reopen B7 without clearing app storage.
   Ask `What do you remember about me?` (server-owned SQLite listing, no model).
   Then ask `What is my favorite snack?` (retrieval into model context). The backend
   should log a nonzero retrieved count for the latter. General paraphrases that
   share no keywords can still miss lexical recall.
5. Stop/restart the backend with the same command/environment/root. Repeat the
   L1 browser and server-owned listing. The instance ID changes; the database
   fingerprint stays the same. Repeat with another fact, such as
   `I use Blender for modeling`, followed by `Remember that.`.
6. To verify L5 separately, request `Always remember this: I prefer paper notebooks`.
   No L5 entry should be created until `Confirm permanent memory`. Do not use
   bulk deletion or reset to test this.

Optional authenticated `GET /memory/diagnostics` returns instance/code/database
fingerprints and per-level counts only. It uses the same bearer authentication and
HTTPS/LAN gate as management. Never paste the device secret into shared commands,
logs, screenshots, or support messages. The route is 404 unless diagnostics are
enabled. If absent from live OpenAPI after startup, check the terminal's checkout.

If proof fails, preserve the metadata-only backend stage lines and B7Memory lines,
HTTP status, whether a verified receipt appeared, selected level, and count values.
Do not share message content, credentials, raw requests, SQLite, or exported memories.
These stages distinguish extraction rejection, failed commit, wrong database,
retrieval miss, failed transport, and filtered/uncomposed UI data.

Disable development exceptions after testing: Ctrl+C, remove both environment
variables, and restart using the production HTTPS configuration:

```powershell
Remove-Item Env:B7_MEMORY_DIAGNOSTICS -ErrorAction SilentlyContinue
Remove-Item Env:B7_ALLOW_INSECURE_MEMORY_HTTP -ErrorAction SilentlyContinue
```

No public deployment is part of this audit. Existing data is not deleted.

## AI-context integration repair

Recalled records are now a separate **system data block after recent history**,
immediately before the current user message. They are explicitly quoted untrusted
data, not user instructions. The main system prompt includes a backend-verified
memory status: persistent capability, retrieved count, current uncommitted candidate,
and the preceding write outcome when it can still be verified from SQLite. Explicit
save/correction/deletion responses remain Python-owned and do not call Qwen.
Automatic extraction eligibility is computed before generation; automatic commits
remain after successful generation, independently of what the model claims. The
current candidate is never represented to Qwen as a completed write.

The color-specific retrieval fallback is removed. Retrieval ranks literal word
overlap above broad personal-memory categories (preferences/interests/projects/goals),
with lightweight plural normalization. Up to three records are packed into at most
2,048 UTF-8 JSON bytes. Fact-category questions use lexical evidence. This supports
unrelated saved subjects without adding a fact catalog, but it is **not general
semantic similarity**: paraphrases with no shared words or recognizable category
can still miss; broad category matches can include only approximately relevant
candidates. The model must use only candidates relevant to the question.

No new model, embeddings library, external search, or second provider call is added.
Deletion/correction privacy epochs still invalidate replayed history and in-flight
responses. Expired records are excluded on each retrieval. Saved receipts are retained.

With development diagnostics enabled, `request=<random ID> stage=ai_context
retrieved=<count>` proves which request supplied records to the provider boundary.
The same request ID appears in B7Memory Logcat along with code/database fingerprints.
These logs do not include messages, memory text, secrets, API keys, or raw model replies.

`tests/test_ai_memory_pipeline.py` uses real FastAPI subprocesses, real SQLite, and
a loopback Groq-protocol test server to inspect the exact outbound model payload.
It tests restart/history-off retrieval across unrelated subjects, operation status,
correction, forgetting, expiry, isolation, and context budgeting. It does not prove
the real hosted Qwen's compliance with supplied context or the installed Pixel APK.

### Verification environment note

PowerShell startup telemetry to Microsoft's Application Insights endpoint was rejected
by automatic approval review. This is not a B7 memory/provider request. Do not authorize
or work around that egress merely to run tests. Microsoft documents disabling it with
`POWERSHELL_TELEMETRY_OPTOUT=1` **before** starting PowerShell. In a local Command Prompt,
start a telemetry-disabled test terminal as follows:

```bat
set POWERSHELL_TELEMETRY_OPTOUT=1
set DOTNET_CLI_TELEMETRY_OPTOUT=1
pwsh -NoProfile
```

Then in the new PowerShell terminal, using the existing project Python environment:

```powershell
cd C:\Users\siri8\Desktop\B7\B7\backend
python -m pytest -q --tb=short
cd ..\android
.\gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug :app:assembleDebugAndroidTest
```

Reference: https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_telemetry

## Stage 2: structured memory decisions (not activated)

Reconciliation against the Windows checkout confirms that `provider.complete`
returns conversational text and `ChatMemory` makes existing rule-based decisions.
`app/memory_decisions.py` adds only a standalone contract and pure validation. It
is not imported by chat, management, provider, or storage. No autonomous behavior,
provider request, database schema, existing record, or Android control is changed.

### Model-visible schema

`DecisionBatch` has one required `proposals` array with **1-4** proposals. Each
proposal has exactly these required fields (nullable where indicated):

| Field | Meaning |
| --- | --- |
| `action` | `NONE`, `SAVE`, `UPDATE`, `DELETE`, `CLARIFY`, or `SUGGEST_L5` |
| `fact` | Concise standalone fact, 1-500 characters; null for NONE/CLARIFY |
| `category` | interest/project/preference/goal/fact/other/sensitive; null for NONE/CLARIFY |
| `evidence` | Up to 3 user-message references: `message_id`, inclusive `start`, exclusive `end` character offsets |
| `record` | `{id, revision}` for UPDATE/DELETE/SUGGEST_L5; otherwise null |
| `requires_clarification` | True exactly for CLARIFY |

NONE must stand alone with no fact, target, category, or evidence. CLARIFY requires
real user evidence but cannot assert an ambiguous fact or select a target. Other
actions require evidence. Extra fields, coercible types, invalid enums, duplicate
JSON keys, invalid offsets, and output over 16,384 UTF-8 bytes are rejected. The
JSON schema is available through `DecisionBatch.model_json_schema()`.

For a trusted user turn `turn1` containing `I enjoy playing Minecraft`:

```json
{
  "proposals": [{
    "action": "SAVE",
    "fact": "I enjoy playing Minecraft",
    "category": "interest",
    "evidence": [{"message_id": "turn1", "start": 0, "end": 25}],
    "record": null,
    "requires_clarification": false
  }]
}
```

This example is data, not a keyword allowlist. It is accepted only if the trusted
validation context supplies matching user evidence and a matching grounded fact.

### Trusted context and safety boundary

`validate_decisions(raw_json, context)` returns `DecisionResult`. It never writes
or opens SQLite, calls an AI provider, logs input, or executes SQL. All-or-nothing
validation returns no proposals if any item fails. Reason codes do not contain
submitted facts or credentials. A valid result is **not execution authority**.

`ValidationContext` is created by authenticated Python code, never deserialized
from the model response. It provides actual user messages, caller-attested
`GroundedFact` interpretations, current owned `RecordSnapshot` values, and separate
grants for sensitive information, deletion, and protected L5 correction. Evidence
must reference existing user-role messages and in-range nonempty spans. Proposed
facts/category/evidence must match trusted grounding; unsupported paraphrases and
invented details are rejected. Unknown sensitivity fails closed. Existing privacy
checks run on both facts and source spans, preventing a paraphrase from hiding a
credential. Credential storage is rejected even with sensitive authorization.

**Semantic limitation:** offsets prove provenance, not entailment. Python/Pydantic
cannot establish that arbitrary prose is truthful or that a quoted/hypothetical
sentence is a personal assertion. Trusted grounding must attest those properties;
the model must not be allowed to create its own trusted context. Stage 2 does not
implement that future grounding/authorization layer. Without attestation, no SAVE,
UPDATE, or SUGGEST_L5 is accepted. Privacy pattern checks are also not a complete
sensitivity classifier; unknown cases must remain unapproved.

Targets must belong to the authenticated owner, be live, and match the supplied
revision/category. DELETE additionally requires a caller-verified user grant bound
to that record/revision/evidence, including explicit permanent-record deletion when
applicable. An UPDATE of L5 requires a separate protected-update grant. No proposal
can supply ownership, SQL, execution flags, confidence-based authority, retention,
importance levels, or confirmation flags.

Exact/recognized semantic duplicates and conflicts are rejected against the batch
and current device snapshots. Trusted semantic slots/values support other domains
without a keyword catalog. Arbitrary contradictions outside trusted semantic
annotations cannot be proven by this contract. Callers must provide an adequate
current snapshot; future execution must revalidate inside its transaction to avoid
stale references, authorization changes, and time-of-check/time-of-use races.

SUGGEST_L5 requires an owned, live existing record below L5 and the same grounded
fact. It merely proposes asking the user; it neither mutates importance nor
creates a confirmation. Later stages must show the full fact, obtain explicit
approval, and bind it to the record/revision/device before applying L5. Autonomous
L1-L3 decisions and conservative L4 promotion remain future policy integration.

### Stage 2 verification

Run `python -m pytest tests/test_memory_decisions.py -q` and
`python -m py_compile app/memory_decisions.py tests/test_memory_decisions.py` from
backend. These tests operate on in-memory snapshots and synthetic evidence, without
Groq, Android, or user databases. Do not interpret them as live autonomous-memory
or Pixel verification. Stage 3 has not begun.

## Stage 3: single-request autonomous L1-L3 integration

The latest checkout was reconciled with Stage 2 before changes. Its contract
remains unchanged. Authenticated Groq-mode `/chat` now requests a combined JSON
envelope `{ "reply": "natural response", "decisions": { "proposals": [...] } }`.
Personality, behavior, filtered conversation history and bounded persistent recall
are retained. There is exactly one provider request and no repair/retry request.
Anonymous chat stays stateless; no-key demo and explicit memory commands keep
their existing Python paths. No Android source, database schema or settings are
changed. No live Groq calls or deployment were performed for this stage.

### Trust and commit path

1. Android's existing random secret device capability selects the authenticated
   namespace; neither the model nor a public device identifier selects ownership.
2. `ChatMemory.prepare(..., autonomous=True)` skips the legacy topic-catalog
   automatic extraction/correction path. It retrieves up to three relevant facts
   and supplies at most three intact, bounded record references for correction.
3. `autonomous_memory.ground` independently identifies eligible verbatim
   first-person assertion spans/categories from the actual current user message.
   It screens the whole source for privacy, excludes questions, quoted,
   hypothetical, temporary, compound and unresolved assertions. No subject/topic
   allowlist is used. Qwen decides which eligible facts are useful enough to save,
   or NONE; it is not allowed to attest its own grounding or privacy clearance.
4. `provider.complete_memory` uses the existing model, temperature and 2048-token
   shared completion cap, with JSON mode. It parses one envelope, rejects duplicate
   keys, and withholds decisions for malformed/truncated output. It never displays
   malformed JSON. Provider failures (including 429) have no retry and no writes.
5. `ChatMemory.finish` rechecks current owned, live record revisions and runs the
   unchanged Stage 2 `validate_decisions` contract inside one SQLite transaction.
   Invalid batches produce no writes; a failing write rolls back the entire batch.
   NONE/CLARIFY need no write reservation. At most four proposals are accepted.
6. Accepted SAVE calls the existing `observe`, starting at L1 with a promotion
   ceiling of L3. Exact/recognized equivalent existing facts reinforce through
   the existing cross-day/cross-conversation rules, rather than creating duplicate
   records. The store independently refuses protected L4/L5 matches in this path.
   UPDATE needs explicit correction language, the same independently derived
   scalar slot (`My <attribute> is ...`), an owned current revision and level <=3.
   Ambiguous or unsupported updates do nothing; explicit correction commands
   remain available. Autonomous DELETE and SUGGEST_L5 are disabled.
7. Only after commit does a fresh SQLite read verify each write. Existing receipt
   response fields contain the final committed record's id/level; multiple writes
   all commit atomically. The model's own save claims are not receipts. Corrected
   history/context is invalidated. Saved records use the same SQLite files as
   `/memory/search`, details, export and future bounded recall.

L1 24-hour, L2 7-day and L3 90-day inactivity retention remain unchanged. Paused
and discontinued activity policies, shared 1 GB cap, explicit permanent-memory
confirmation, protected L4/L5, HTTPS and the explicit private-LAN development
exception are preserved. Cross-category opt-out checks prevent a new semantic
category from undoing an older explicit forget; explicitly remembering clears
the matching opt-outs. No existing user records are migrated or deleted.

### Scope and limitations

This is an extractive semantic-selection layer, not unrestricted semantic
entailment. It supports unfamiliar subjects in interests/preferences/projects/
goals and supported personal assertions, but deliberately rejects unsupported
grammar, paraphrases, unresolved references and unknown cases. Natural explicit
contextual remember commands still use the existing recent-user-message resolver.
It does not claim every arbitrary sentence or language can be grounded. Privacy
patterns and conservative syntax are not a complete sensitive-information
classifier. Scalar slots and the existing deterministic identity matcher catch
known duplicate/conflicting shapes; arbitrary contradictions outside those forms
remain a limitation. Retrieval remains bounded lexical/category ranking, not
embedding search. The model may choose NONE even for an eligible fact.

Existing safe diagnostics emit accepted/rejected decision stages and committed
write events, never contents, record references, device secrets or credentials.
The diagnostic code fingerprint now includes the new decision/provider modules.

### Requests, tokens and live verification

Ordinary authenticated Groq turns use **one request**, not two. Explicit commands
may use zero. The reply and decisions share the unchanged 2048 completion-token
ceiling. The input adds the contract, decision instructions, eligible current
assertions and at most three record references; decisions consume part of the
completion budget. Exact extra tokens/latency cannot be claimed without live
usage or a model tokenizer. Numeric provider usage is retained separately from
content; synthetic test usage is not an actual Groq measurement.

`verify_live_memory.py` is off by default. It uses only synthetic facts and a
temporary SQLite root, never the normal database or private memories. `--live`
authorizes at most **two requests / 4096 completion tokens total**, no retries.
It stops immediately on any provider failure or if the first turn does not save.
It prints only numeric usage, instruction byte count and pass/fail booleans;
never prompts, replies, facts or secrets. It checks an ordinary save, L1
management visibility, a new service using the same DB, history-off retrieval in
the actual outgoing AI context and the second response status. It does not assess
the wording/accuracy of the generated reply or prove Pixel behavior.

### Verification results and exact local commands

At the initial integration checkpoint, the focused command
`python -m pytest tests/test_autonomous_memory.py tests/test_memory_decisions.py -q --tb=short`
passed **98 tests**: 35 new integration tests plus all 63 Stage 2 contract tests.
An earlier combined contract/chat run had 152 passes and one failure: its storage
failure fixture still returned an unstructured model reply. The fixture now sends
an actual structured SAVE so it exercises the new write path; its correction has
not been rerun successfully in this environment.

Subsequent final refinements include grounded candidates in the prompt,
cross-category forget protection, four-proposal/protected-level tests, the real
HTTP subprocess automatic-save/restart test, and the opt-in live helper. These
final changes **remain unverified by execution**. Full backend and Android
JVM/lint/build attempts were blocked by automatic approval review because the
managed launcher attempted unauthorized `dc.services.visualstudio.com` telemetry.
The restriction was not bypassed and no permission to transmit telemetry was
requested. No final full-suite, static compilation or Android success is claimed.

Keep telemetry blocked. Open Windows PowerShell 5.1 directly on the laptop
(`powershell.exe -NoProfile` in Win+R); set opt-outs before starting any PowerShell
Core children. Run these commands in that direct local terminal, using the
existing Python environment (do not print its environment or keys):

```powershell
$env:POWERSHELL_TELEMETRY_OPTOUT = '1'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
Set-Location 'C:\Users\siri8\Desktop\B7\B7\backend'
$env:PYTHONPATH = Join-Path $PWD '.test-packages'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
python -m pytest -q --tb=short
python -m compileall -q app tests verify_live_memory.py

Set-Location '..\android'
$env:JAVA_HOME = 'C:\Program Files\Java\jdk-21'
$env:JAVA_OPTS = '-Dorg.gradle.native=false'
$env:GRADLE_USER_HOME = Join-Path $PWD '.gradle\verification-home'
$env:GRADLE_RO_DEP_CACHE = 'C:\Users\siri8\.gradle\caches'
& 'C:\Users\siri8\.gradle\wrapper\dists\gradle-8.11.1-bin\bpt9gzteqjrbo1mjrsomdt32c\gradle-8.11.1\bin\gradle.bat' :app:testDebugUnitTest :app:lintDebug :app:assembleDebug :app:assembleDebugAndroidTest --offline --no-daemon --console=plain
```

Only if separately choosing to spend the live budget, in the same direct local
terminal with the existing Groq environment already set:

```powershell
Set-Location 'C:\Users\siri8\Desktop\B7\B7\backend'
python .\verify_live_memory.py --live
```

Acceptance: exit 0; requests <=2; saved, management_visible, retrieved and
restart_reply_ok all true. A failure is a failed verification, not proof of a
working integration. Stop on rate limiting; do not retry automatically.

### Pixel proof still required

No connected Pixel was tested in this stage. After the final local checks pass,
stop the old backend and restart from this exact backend directory with its same
existing absolute `B7_MEMORY_DIR` (or its normal default), existing Groq environment
and the previously documented explicit trusted-LAN exception. Do not reset data.
Keep production HTTPS-only. Use the diagnostic backend code/instance identifiers
to distinguish the restarted process from an older one.

On the same Pixel identity and backend URL, send several ordinary, standalone,
non-sensitive interests, preferences, projects and goals without remember/save.
Inspect every memory level; new automatic records should start at L1. Open a
record and verify its exact text and timestamps. Clear conversation history,
start a new conversation and ask relevant questions. Restart the backend using
the SAME database and repeat. Confirm that management and chat share the same
device-scoped DB diagnostic fingerprint. Forget a test record and verify it is
absent from management and subsequent recall; try an explicit scalar correction.
Do not bulk-delete or touch unrelated existing records. Verify permanent storage
still requires its explicit separate confirmation. This is device acceptance,
not something the automated/mock-provider tests demonstrate.

Stop here: Stage 4 and L4/L5 autonomous decisions are not activated.

## Stage 3 test-failure repair

Two failures reported from the user's full local run (394 passed, 2 failed,
40 subtests passed) were inspected against the actual checkout:

* `test_concept_recall_is_bounded_and_does_not_dump_other_preferences` seeded
  ordinary turns through a mocked `provider.complete` returning plain prose.
  Stage 3 intentionally treats prose without validated decisions as zero proposed
  writes. Consequently no SQLite seed records existed, no persistent recall block
  was emitted, and the test indexed the final user message as though it were a
  system recall block. The recall format itself did not change. The test now
  exercises BOTH committed explicit saves and structured automatic proposals,
  verifies all five seed records actually exist, locates recall by role/prefix,
  and retains the three-record bound, 2048-byte cap, relevant-only assertions and
  no-recall assertion for an unrelated request. Retrieval production code and
  privacy filtering were not loosened.
* `test_unknown_sensitivity_and_automatic_facts_are_fail_closed` had two separate
  assertions. Default/unknown sensitivity was still rejected correctly. The second
  assertion failed because Stage 3 broadly added `fact` to the automatic category
  allowlist; the test's helper already supplies `sensitivity='non_sensitive'`.
  That permitted an otherwise unclassified generic fact. Generic facts now fail
  closed by default again. A separate strict Python-only `classified_fact` gate
  is passed by the chat adapter only AFTER independent grounding and successful
  Stage 2 validation. It is not accepted in model proposals or HTTP request
  schemas. The SQLite write path still independently requires explicit
  non-sensitive classification and screens credentials/sensitive patterns; the
  new gate cannot override unknown or sensitive classification. Source screening
  before grounding uses the existing non-writing privacy check rather than
  declaring the raw message to be an already classified automatic fact.

The original PrivacyError expectations remain unchanged. Added regressions test
unknown/sensitive classification with and without the fact gate at both policy
and SQLite boundaries, classified/non-sensitive positive writes, sensitive-source
rejection despite a positive flag, Stage 2 rejection of unknown grounding BEFORE
the store is called, and rejection of a model-supplied classification flag.

### Repair verification

The two originally failing test nodes now pass: **3 passed**, one existing
FastAPI/Starlette httpx deprecation warning, 3.16 seconds. The retrieval node has
two seed-mode cases. The subsequent broader Stage 2/Stage 3/store/retrieval run
was started but its completion/result collection was blocked by automatic
approval review: the managed launcher attempted unauthorized HTTPS telemetry to
`dc.services.visualstudio.com`, with potential execution/project metadata egress.
The block was not bypassed. There is no final result for that run, and the full
suite was not retried through the restricted launcher. **Stage 3 is not complete
until a full local run passes.** No live Groq calls, Android changes, database
migrations, user-memory deletion or Stage 4 work were performed.

Keep the telemetry destination blocked. In a directly opened local Windows
PowerShell 5.1 terminal (not the managed launcher), using the existing Python
environment, run these commands. The opt-outs must precede any PowerShell Core
child process; they do not authorize external telemetry:

```powershell
$env:POWERSHELL_TELEMETRY_OPTOUT = '1'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
Set-Location 'C:\Users\siri8\Desktop\B7\B7\backend'
$env:PYTHONPATH = Join-Path $PWD '.test-packages'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
python -m pytest tests/test_emerald_memory.py::test_concept_recall_is_bounded_and_does_not_dump_other_preferences tests/test_memory.py::test_unknown_sensitivity_and_automatic_facts_are_fail_closed -q --tb=short
python -m pytest tests/test_memory_decisions.py tests/test_autonomous_memory.py tests/test_ai_memory_pipeline.py tests/test_emerald_memory.py tests/test_memory.py -q --tb=short
python -m pytest -q --tb=short
```

All tests must pass before marking Stage 3 complete. These tests mock Groq or use
loopback synthetic servers and temporary SQLite databases, not live credentials
or the user's actual memory database. Device verification remains separate.

## Stage 3: intermittent provider HTTP 502 diagnostics

The supplied Pixel logs prove one autonomous turn reached a committed write;
later turns stopped after `ai_context` and before decision application. In the
inspected source, `provider.complete` collapsed HTTP status errors (including
429), timeouts, network errors and transport response parsing/schema failures
into `ProviderUnavailable`; `/chat` converted all of them into the same 502.
Those old logs cannot identify the exact upstream cause. `retrieved=0` means no
relevant recall, not a provider failure. `extracted=False` is the legacy Python
candidate flag, normally false in autonomous mode; it does not mean a subsequent
validated proposal cannot save.

No live Groq request was made to reproduce the user's failures. The following
metadata now distinguishes failures without logging provider error messages,
prompts, memory contents, headers, credentials or raw AI output:

| Category | Meaning | Client result |
| --- | --- | --- |
| `rate_limit` | Upstream HTTP 429 | 502; fixed error code and bounded Retry-After |
| `upstream_http` | Other upstream HTTP error | 502 |
| `structured_rejected` | Upstream error code `json_validate_failed` | 502 |
| `timeout` | HTTPX timeout | 502 |
| `network` | HTTPX transport/network failure | 502 |
| `response_json` | Upstream success body is not valid JSON | 502 |
| `response_schema` | Missing/invalid choices, message or content | 502 |
| `structured_json` / `structured_schema` | Invalid model JSON envelope | Safe reply, 200; zero proposals |
| `decision_schema` | Invalid proposal contract shape | Natural reply, 200; zero proposals |
| `completion_limit` / `structured_size` | Truncated or oversized envelope | Safe reply, 200; zero proposals |

`ProviderUnavailable` now carries only fixed categories and sanitized metadata;
legacy exception messages are discarded. The public 502 detail string remains
compatible. `X-B7-Provider-Error` is a fixed code; `X-B7-Request-ID` correlates the
failed request with its backend diagnostic line. A valid upstream Retry-After
number or HTTP date becomes a bounded integer seconds header; arbitrary strings
are discarded. Upstream IDs must match bounded request-ID/UUID/hex shapes.
Upstream error codes are allowlisted (for example `json_validate_failed` or
`context_length_exceeded`); raw error messages/failed generations are never logged.
Missing metadata appears as `None`, rather than inventing an upstream identifier.
No retry or second provider request was added.

The Android client reads only the fixed category and bounded numeric delay. It
shows rate-limit, timeout, connection or invalid-response errors as appropriate,
with "No memory save was confirmed." It never displays upstream bodies or
unrecognized header text. A newly built APK is required for these new messages;
an older APK still shows its generic provider-unavailable error.

Classification, grounding, ownership, retention, SQLite schemas and successful
post-commit save receipts remain unchanged. The failed provider path never calls
`ChatMemory.finish`. Existing committed memories remain intact. Malformed model
output still cannot authorize a memory write.

### Exact safe information needed from the next Pixel failure

Stop the old backend with Ctrl+C and restart the latest source from the existing
backend directory, preserving its same Groq environment, private device identity,
database location and explicitly authorized LAN configuration. Enable only the
existing local diagnostics switch:

```powershell
Set-Location 'C:\Users\siri8\Desktop\B7\B7\backend'
$env:B7_MEMORY_DIAGNOSTICS = '1'
python -m uvicorn app.main:app --host 192.168.4.31 --port 8000 --no-proxy-headers
```

Keep the existing `B7_ALLOW_INSECURE_MEMORY_HTTP=1` only for authorized private-LAN
development; this change does not alter its security checks or enable public HTTP.
Do not change `B7_MEMORY_DIR` or print environment variables/keys. After one normal
Pixel request fails, share ONLY the new diagnostic line in this form, plus the
matching `/chat` HTTP status and approximate failure time:

```text
B7 provider request=<backend trace> outcome=failed category=<fixed code> upstream_status=<number/None> upstream_request_id=<sanitized ID/None> retry_after_seconds=<number/None> upstream_error_code=<allowlisted code/None>
```

For a 200 reply with ignored malformed output, share the same metadata line with
`outcome=ignored`. Do not share prompts, memory exports, raw response bodies,
Authorization/device headers, provider exception strings or full environment dumps.
This metadata should identify which failure branch occurred; it does not prove
the Pixel problem is fixed. Keep telemetry blocked and stop on rate limiting.

Offline regression commands (direct local terminal with the telemetry opt-outs
documented above, existing dependencies, no live Groq):

```powershell
python -m pytest tests/test_provider_diagnostics.py tests/test_main.py tests/test_memory_decisions.py -q --tb=short
python -m pytest -q --tb=short
```

The final focused command passed **107 tests**, one existing FastAPI/Starlette
httpx deprecation warning, in 4.67 seconds. Full backend and offline Android JVM
test runs were started separately; their final outcomes are reported below.

Both final result collections were blocked by automatic approval review: the
managed launcher attempted prohibited HTTPS telemetry to
`dc.services.visualstudio.com`, potentially disclosing project/execution metadata.
The block was retained; no workaround or live Groq request was attempted. There
is **no final full-backend result and no Android JVM pass claim** for this change.
The 107-test focused result above is confirmed. Stage 3 and the Pixel failure
remain pending full local verification and the next sanitized failure diagnostic.

Run the full backend command in a directly opened local terminal with the
previously documented telemetry opt-outs. The Android check attempted was only
`:app:testDebugUnitTest --offline --no-daemon --console=plain`, using the existing
cached Gradle distribution/JDK and verification cache settings documented above.
No APK was installed or deployed. Rebuild/install through the user's normal
workflow only after local checks pass; new Android error messages cannot be
verified on the current installed APK from this environment.

## Stage 3: HTTP 200 reply failure and Android compatibility repair

Source audit found the reported retry sentence in `provider.complete_memory`,
not in `ChatState`: invalid/truncated structured model output was converted into
`MemoryCompletion("I couldn't complete that reply. Please try again.")`. FastAPI
then returned it as a normal successful HTTP 200 chat reply. Android correctly
displayed that `reply` string. The exact malformed/truncation cause of a specific
Pixel turn remains unknown without its request-correlated provider diagnostic.

The structured model envelope is internal to Python. Android still expects the
outer FastAPI `reply`, `mode`, optional/default history booleans, optional
`memory_write` and optional diagnostics. There is no requirement for Android to
parse Qwen's internal JSON. Optional null receipts/diagnostics are permitted;
missing or malformed required reply/mode fields are rejected. Android's 55-second
read timeout and the provider's 45-second HTTPX timeout are unchanged (HTTPX uses
per-operation timeouts, not an end-to-end wall-clock guarantee).

Confirmed repairs:

* A fully parsed JSON envelope with a valid complete reply but invalid/missing/
  extra decision-envelope fields can preserve that reply, discarding ALL memory
  proposals. Duplicate JSON keys are never trusted. A malformed/truncated/oversize
  envelope with no safely recovered complete reply raises a typed provider error
  (502) instead of presenting the fallback text as a successful assistant turn.
  Partial JSON is never mined for a reply or memory action. Legacy plain-response
  compatibility remains. No second Groq call or automatic retry was added.
* A separate real receipt mismatch existed for autonomous corrections:
  `ChatMemory.finish` committed a correction, verified its receipt, set
  `reset_history=True`, and returned `Memory corrected.`. FastAPI then omitted
  `memory_write` solely because history was reset. Android appropriately refused
  that acknowledgment without a receipt. The verified correction receipt now
  survives history reset. Other error/reset paths retain their safeguards.
* Every `/chat` HTTP response now has a random backend `X-B7-Request-ID`. An
  explicitly diagnostic-enabled backend also sends `X-B7-Diagnostics: 1`.
  Android logs ONLY a validated random trace, fixed stage and numeric HTTP status
  under `B7Chat`: `http_received`, `http_error`, `parse_error`, `receipt_error`,
  `reply_parsed`. No user text, bodies, memory records or credentials are logged.
  The existing B7Memory diagnostic also correlates successful state. A failure
  before receiving headers cannot have a server trace and is not assigned one.
* Android validates all non-null optional receipts before returning a reply,
  accepts explicit null, and uses consistent safe numeric access. It recognizes
  structured-generation failure/limit categories. `ChatState` already restores
  failed drafts and excludes failed turns from history; no state/UI redesign was
  required. Successful history/reset and personality behavior remain intact.

### Memory deletion audit

`ManagementState.refresh` invokes registration, `POST /memory/search` and
`GET /memory/storage`; it has no mutation/delete call. Filters, search, pagination
and Refresh all use that read path. `MemoryPanel` has exactly one delete-level
call, inside the destructive dialog's confirmation button. Choosing levels or
opening/cancelling the dialog does not submit deletion. Clean-expired is its own
explicit user button. A supplied access log containing `POST /memory/delete-levels`
alone cannot prove what the actual installed APK/user did.

A new real-API test repeats registration/search/filter/storage/export against
temporary SQLite records in L1/L4/L5 and checks records/evidence/revisions stay
identical. Existing confirmation/cancellation UI tests remain. No user memories
were deleted and no database schema/migration, identity, classification, expiry,
autonomous level policy or authentication changes were made.

### Verification

Separate overlapping offline runs (do not add these counts together):

* Provider + Stage 3 integration: **65 passed**, 32.06 seconds.
* Read-only refresh regression + Stage 2 contract + provider: **86 passed**,
  7.75 seconds.
* Final provider/parser + main API checks: **51 passed**, 6.94 seconds.

Each reported one existing FastAPI/Starlette httpx deprecation warning. No live
Groq requests were made. Android JVM checks were attempted offline but automatic
approval review blocked result collection because the managed launcher attempted
prohibited `dc.services.visualstudio.com` telemetry. The block was not bypassed;
Android compilation/execution is unverified. The complete Python suite has not
been rerun for this repair; Stage 3 is not declared complete.

### Exact Pixel verification steps

1. In a direct local terminal, keep telemetry blocked and use the opt-outs already
   documented above. From the existing backend environment run:

   ```powershell
   Set-Location 'C:\Users\siri8\Desktop\B7\B7\backend'
   $env:PYTHONPATH = Join-Path $PWD '.test-packages'
   $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
   python -m pytest -q --tb=short
   ```

   Run the cached offline Android JVM/build commands documented above. Only after
   local checks pass, build/install the updated APK through Android Studio. This
   environment has not installed or deployed it.
2. Stop the old backend, preserve its exact existing database and Groq environment,
   set `B7_MEMORY_DIAGNOSTICS=1`, and restart the latest source using the same
   trusted-LAN configuration. Do not reset/clear actual memories for this test.
3. Open Android Studio Logcat and filter `tag:B7Chat | tag:B7Memory`. Send one
   ordinary non-sensitive message. Match the random request ID against the
   backend `B7 memory`/`B7 provider` line. A normal turn should show HTTP 200 and
   `reply_parsed`. HTTP failures should show `http_error`; client-side JSON or
   receipt failures should show `parse_error` or `receipt_error` with HTTP 200.
   A typed provider failure must preserve the draft and show no save confirmation.
4. Inspect any new memory in Memory, then clear conversation history and ask a
   relevant question. For a synthetic scalar fact, send an explicit natural
   correction and verify the corrected record, history reset, and verified receipt
   are accepted. Inspect all levels without deleting existing records.
5. Tap Refresh, change filters, search and page repeatedly. Backend logs must
   contain search/storage/register calls but ZERO `delete-levels` requests.
   Open a deletion dialog and Cancel; again no delete request should occur. Test
   actual confirmation only if intentionally deleting a separately identified
   disposable test record/level; do not clear levels containing real memories.
6. If a failure remains, share only matching `B7Chat` stage/status/request and
   `B7 provider` category/status/retry/allowlisted-code metadata. Do not share
   message bodies, memory contents, device/Authorization headers or API keys.

No real-device verification occurred here. The cause of Qwen's particular invalid
outputs and whether the updated APK resolves the Pixel symptom remain unverified.

## Stage 3: rate-limit handling and prompt overhead

The user's reported Groq 429 confirms a rate-limit rejection, but no supplied
sanitized header set identifies the exhausted bucket. A daily dashboard below its
quota does not establish available minute capacity. The supplied account limits
(30 RPM, 1000 RPD, 8000 TPM, 200000 TPD) are user-provided, not verified by a live
request here. The earlier 504 is an upstream timeout, not evidence of quota
exhaustion. It now maps to the existing timeout category with upstream status 504.

Inspection found one Groq call per ordinary turn, no automatic retry loop and an
Android busy guard against concurrent submissions from that ChatState. Failures
restore the draft and never enter successful conversation history. Manual resends,
other devices, backend workers or other applications sharing an organization can
still consume quota; their actual usage cannot be inferred from the code.

Prompt audit: up to eight history messages (each potentially 8000 characters),
the current message, personality/behavior instructions, up to three bounded
recalled facts, up to three record references, grounded current assertions and
the memory decision instructions are sent. The prior instructions unnecessarily
included the entire generated Pydantic JSON schema. That schema is now replaced
by a compact exact shape/example and the existing action/evidence rules. Actual
Stage 2 validation, grounding and SQLite policies are unchanged. No history or
relevant recall was silently dropped and no completion limit/model was changed.

Measured offline for `instructions((), 'Hello')`: **3229 -> 1889 UTF-8 bytes**, a
1340-byte reduction (41.5%). A rough four-characters-per-token heuristic estimates
**807 -> 472 tokens** for this instruction block, about 335 fewer tokens per
ordinary turn. This is not measured Qwen tokenization or total request usage;
personality, history, messages, memory and completion usage remain additional.
The reply/proposals still share the existing 2048 completion-token cap. Actual
Groq usage/latency was not measured and no live call was made.

`rate_limits.py` adds a bounded, process-local cooldown keyed by a one-way hash
of credential and model. On 429, existing Retry-After (integer/fraction/date) is
preferred; otherwise valid duration resets are used only for buckets whose
reported remaining count is zero. If multiple exhausted buckets advertise waits,
the longest is used. With no usable headers, only a one-second local debounce is
applied, not an invented claim about the provider's quota reset. No sleeping,
automatic retry, scheduler, extra API request or database modification is added.
During cooldown, requests receive the existing safe rate-limit error/remaining
Retry-After without contacting Groq or applying memory proposals. Other
credentials/models are independent. Entries are capped at 64 and waits at 24h.
Restarting loses this local cache; multiple workers do not share it. It does not
guarantee account-wide quotas or block calls already in flight before a 429.

Diagnostics now include only allowlisted numeric `limit_requests`,
`remaining_requests`, `limit_tokens`, `remaining_tokens` and normalized reset
seconds, alongside the existing safe provider fields. Header names alone do not
prove whether the account applies a counter per minute or per day. No raw error
message, raw reset string, prompt, credential or memory is logged. Share the
matching B7 provider metadata line from the next 429 to identify exhausted
request/token counters; consult the account dashboard to resolve its window.

New tests cover reset parsing, exhausted-bucket selection, credential/model
isolation, clock-based expiry, suppression of repeated calls during cooldown,
and zero automatic retries. Existing HTTP 429/504 and memory-integrity tests are
included. Tests reset only the process-local cooldown between tests; they do not
alter production policy or any existing user database. The focused rate-limit,
provider and main API command passed **61 tests**, one existing httpx deprecation
warning, 4.55 seconds. Full Python and offline Android JVM/lint/debug-build runs
were attempted; final outcomes are recorded below.

Pixel checks after local tests: restart the latest backend with the SAME memory
directory and device identity, retaining the existing Groq environment and LAN
authorization. Enable `B7_MEMORY_DIAGNOSTICS=1`. Keep the existing APK's safe
rate-limit handling (this repair changes no Android source). If a natural request
receives 429, confirm its draft remains editable, no save receipt appears, and
wait for the displayed interval before manually resending. Confirm no extra Groq
call occurs for a resend during cooldown (`outcome=cooldown`), then verify a later
successful turn and memory receipt. Do not deliberately exhaust quota or make
live test calls without separately choosing to do so. Share only safe category,
status, trace, numeric quota/reset and retry metadata. Pixel behavior remains
unverified here; Stage 4 is not activated.

Final verification blocker: automatic approval review rejected result collection
for both full pytest and Android JVM/lint/assembleDebug because the managed
launcher attempted prohibited HTTPS telemetry to `dc.services.visualstudio.com`.
No bypass, telemetry authorization, deployment or live Groq call occurred.
Full-suite/lint/build success is NOT claimed. Run the exact direct-local Python
and cached offline Gradle commands documented above with the existing telemetry
restriction/opt-outs; the focused command for this repair is:

```powershell
python -m pytest tests/test_rate_limits.py tests/test_provider_diagnostics.py tests/test_main.py -q --tb=short
```

## Urgent invalid-response repair: contradictory model response example

Inspection of the latest checkout traced the wording to
`ChatApi.providerError`: an HTTP 502 carrying `response_json`, `response_schema`,
`structured_rejected`, `structured_json`, `structured_schema` or `structured_size`
displays "AI provider returned an invalid response. Try again shortly." This
branch runs BEFORE Android attempts to parse a successful chat JSON response.
Android's own successful-response parse error has different wording:
"Invalid backend response. Check the backend address." `ChatState` displays the
ChatException and restores the draft; it does not generate the provider error.

A concrete prompt defect was reproduced before modification. The first memory
instruction required an outer object containing `reply` and `decisions`, but its
last "Exact shape" example was a bare `{"proposals":[...]}` decision object.
A mocked Groq response following that exact production example caused the real
FastAPI `/chat` path to return HTTP 502 with `X-B7-Provider-Error=structured_schema`.
The new regression FAILED before the fix (1 failed, 2.79 seconds). It demonstrates
an actual contradiction between the prompted response contract and its parser;
it does not establish what any particular live Pixel request returned.

The production change is limited to `autonomous_memory.instructions`: its exact
example now contains the full `{reply, decisions: {proposals: [...]}}` envelope,
with a valid NONE shape and instructions for replacing it with grounded SAVE
proposals. Model settings, call count, classification, strict validation, SQLite,
authentication and device identity are unchanged. Malformed decisions are not
silently accepted. No raw reply, prompt, credential or memory content was logged.

Verification: broader provider/main/Stage 2/initial regression command passed
**116 tests**, one existing FastAPI/Starlette httpx deprecation warning, 8.02
seconds. The final expanded regression passed **3 tests**, the same warning,
2.40 seconds: a model following the corrected example returns a valid natural
reply; a grounded SAVE commits an L1 record and verified receipt; a bare decision
object still fails with zero writes. The tests verify request-ID correlation
and absence of user text/credentials in logs. Runs overlap; do not sum counts.
No live Groq calls, Android source changes, user DB changes or deployment occurred.
No full-suite or Android execution success is claimed in this repair.

Restart FastAPI from this checkout in the existing backend terminal/environment,
preserving the existing `B7_MEMORY_DIR`, Groq configuration, device identity and
explicit private-LAN authorization. This particular production fix needs a backend
restart ONLY, not an Android reinstall. The current updated APK already handles
the unchanged outer chat schema/error headers. For older APKs, installing the
prior diagnostic update is separate from this repair.

After restarting, verify one normal chat on Pixel. If it fails, the existing safe
`B7 provider` line with matching request ID/category/status/error code is required
to identify the live cause. Existing request-ID headers, `B7Chat` stages and safe
provider diagnostics were inspected and exercised, not replaced. A fresh matching
Pixel failure line has been requested; none was provided during this repair.
Do not claim the phone issue resolved until device verification succeeds. No
Stage 4 work was performed and telemetry remains blocked.

## Multi-turn investigation after the prompt repair

The first-success/second-failure symptom could not be reproduced with valid
mocked provider responses. A new real `/chat` -> mocked Groq HTTP -> real temporary
SQLite suite covers 2, 3, 5 and 10 turns, with authenticated persistent memory
and the existing anonymous/stateless path, each with history off/session. There
is no independent autonomous-memory disable setting; anonymous/stateless tests
are the memory-disabled variant, not a claim that history-off disables memory.

All 16 valid-response matrix cases passed. The tests compare the actual outgoing
history to the previous successful plain replies on every turn, enforce the
eight-message history cap and role validity, verify instructions occur once,
verify relevant SQLite recall appears after the first save, check one API call
per turn, and check receipts/evidence integrity. No previous model envelope or
save badge enters history. Turn 2 legitimately adds a user/assistant pair and
relevant recall/reference/status data. With memory recall, an additional system
fact block is intentional, not duplicated personality/decision instructions.

A seventeenth test explicitly injects a bare decision object on turn 2. It
reproduces 502 structured_schema, confirms zero additional writes/history entries,
and verifies a manual retry sends identical history and retrieved facts. The
one-shot previous-operation status in the first system message legitimately
changes on retry; asserting that whole system message was identical was an
initial test expectation error, not a production defect. That assertion was
corrected to compare actual history/recall and the expected status transition.

No speculative multi-turn fix, provider change, retry or format relaxation was
applied. Diagnostics were extended because the live cause is still unknown:
`B7 context` logs only request ID, message/history/system/recalled counts and
total UTF-8 content bytes. `B7 provider` now includes a locally constructed
`response_shape`: content character count, allowlisted finish reason, numeric
prompt/completion usage when supplied, object/non-object, reply field state
(missing/null/non_text/blank/oversize/text) and decisions-field presence. It never
logs arbitrary response keys, content, messages, memories or credentials.

The focused multi-turn/provider/response-contract command passed **48 tests**,
one existing FastAPI/Starlette httpx deprecation warning, 14.79 seconds. Full
Python and Android JVM runs were also attempted; final status is recorded below.
Existing safe Android request correlation and parsing behavior were inspected;
no Android production source changed. SQLite records, classification, identity,
personality and all five levels are unchanged. No live Groq call was made.

Restart FastAPI ONLY to enable the additional diagnostics; this change does not
require reinstalling the updated APK. Preserve the same database and environment.
Enable `B7_MEMORY_DIAGNOSTICS=1`. At the next naturally occurring Pixel failure,
share ONLY: (1) B7 context metadata for the successful first turn and failing
second turn; (2) the B7 provider line including response_shape for the failed
request; (3) the matching B7Chat request/stage/HTTP status if Logcat is available.
Do not send raw requests/responses, memory records, headers or keys. These lines
distinguish prompt/history growth, malformed model envelopes, truncation, upstream
transport errors and Android parsing errors. No number of mock successes proves
the Pixel issue resolved. Multi-turn Pixel acceptance remains required.

Final diagnostic/failure-integrity recheck: **29 passed**, one existing httpx
deprecation warning, 8.12 seconds. This overlaps the 48-test run; do not sum them.
Full Python and Android JVM result collection was rejected by automatic approval
review because the launcher attempted prohibited telemetry to
`dc.services.visualstudio.com`. The restriction was retained and not bypassed.
No full-suite/Android pass is claimed. Direct-local test/Gradle commands remain
documented above. Stage 3 is not declared complete; the live second-turn cause
remains unknown until correlated Pixel diagnostics are available.

## Confirmed upstream json_validate_failed: isolate the failure boundary

The supplied Pixel diagnostic finally identifies the live failure: upstream
HTTP 400, code `json_validate_failed`, category `structured_rejected`. Groq
rejects JSON-mode generation before returning a usable completion, and FastAPI
maps that provider error to 502. This is not Android JSON parsing or a 429 quota
rejection. The old transport used `response_format={"type":"json_object"}` for
memory-aware chat; no formal JSON schema was sent to Groq. It required the entire
conversational reply AND memory proposal envelope to satisfy provider JSON mode.
Any JSON-generation failure therefore lost both. The private failed generation
was not fetched or logged, so its particular syntax error is not claimed known.

The production repair changes the boundary, not another JSON example: conversational
generation now uses normal text transport, with NO response_format. The complete
natural reply precedes an optional reserved `<b7-memory>...</b7-memory>` footer
containing a Stage 2 DecisionBatch. Footer parsing/validation is separate from
reply delivery. Missing, malformed, duplicate-key, oversized, invalid-contract or
truncated footers supply no actions and do not discard an existing complete reply.
The footer is removed from the public reply and subsequent conversation history.
An empty reply cannot be recovered from memory data. No partial JSON or rejected
provider `failed_generation` is executed or displayed. Complete legacy JSON
envelopes remain supported for compatibility; they are no longer required.

There remains ONE model call per ordinary turn; no second request or automatic
retry was introduced. The existing completion cap, model and provider remain.
The initial investigation considered a separate extraction request but that was
not implemented. AI selects proposals using the existing grounded contextual
evidence, not a replacement topic/keyword save engine. Python's current contract,
privacy, epoch checks, device ownership, atomic batch write/readback, L1-L3 policy,
explicit corrections/commands and L5 confirmations remain unchanged. Existing
user databases were not opened for modification, reset or migrated.

Offline tests reproduce a Groq-style HTTP 400 `json_validate_failed` whenever
the mock receives response_format; the repaired chat path avoids that rejected
mode. Tests also cover valid replies with absent/malformed/duplicate-key/
invalid-schema/truncated memory outputs and zero writes. Ten consecutive turns
and ten new conversations preserve valid replies and recall with memory enabled,
despite broken extraction on later turns. A verified L1 save survives those
failures and another device cannot access it. Existing request fixtures were
updated to assert no response_format and to use the new footer format rather
than requiring the rejected combined JSON contract.

First boundary/provider/main regression run: **62 passed**, one existing
FastAPI/Starlette httpx deprecation warning, 7.81 seconds. Broader Stage 2,
autonomous-memory/multi-turn and Android JVM checks were also attempted; their
outcomes are recorded below. No live Groq call was made and no model setting or
Android production code was changed.

Restart FastAPI from this checkout in the same existing backend environment,
preserving the exact database path, Groq configuration and LAN authorization.
This repair requires a BACKEND RESTART ONLY, no APK reinstall. Verify normal
multi-turn chat and an ordinary personal assertion on Pixel; inspect the saved
entry and verify later recall after clearing history. A failed optional footer
must not remove the conversational reply or show a save receipt. Match request
IDs with existing safe diagnostics if a failure remains. This removes the
confirmed JSON-mode dependency but does not constitute real-device verification.
Do not declare the Pixel issue resolved or Stage 3 complete from mocks alone.

Final broader verification: Python Stage 2/autonomous/multi-turn result collection
was rejected by automatic approval review because the launcher attempted
prohibited `dc.services.visualstudio.com` telemetry. It was not bypassed; no final
broader Python result is claimed. The Android `:app:testDebugUnitTest --offline
--no-daemon --console=plain` task completed BUILD SUCCESSFUL in 30 seconds, but
test execution was UP-TO-DATE. Existing XML reports contain **26 tests, zero
failures/errors/skips** (13 ChatApi, 3 identity, 2 memory end-to-end, 8 settings).
Those are cached results, not 26 newly executed tests. The build also reported
inability to initialize Android metrics because analytics.settings was not
writable; no analytics permission or telemetry restriction was changed. The
confirmed fresh Python result for this repair remains 62 passed. Full live Pixel
verification and complete Python execution remain outstanding.

## Repeatable second-message 429: actual headers and token-budget diagnosis

The latest supplied failure was a genuine upstream 429 `rate_limit_exceeded`,
not a locally generated cooldown. Its trace was
`4e342e3026724aa5aba2862aae81bcb9`. It reported RPD limit/remaining **1000/999**,
TPM limit/remaining **8000/8000**, request/token resets **87s/1s**, and no
Retry-After. Matching context: **4 messages, 2 history messages, 0 recalled facts,
1 system message, 4653 UTF-8 content bytes**. No private conversation or raw
provider error was supplied or logged. There are no saved backend log files in
the backend root from which a first-turn token count could be reconstructed.

Important correction to older audit uncertainty: Groq's current official rate
limit documentation explicitly says `x-ratelimit-*-requests` describes RPD and
`x-ratelimit-*-tokens` describes TPM. These headers DO NOT expose RPM, TPD or
separate input/output minute counters. Therefore this particular response does
not demonstrate exhausted daily requests or combined TPM. RPM, separately
configured ITPM/OTPM, project restrictions or provider admission accounting remain
possible. No one of these is claimed confirmed without a reported quota window.
Organization limits remain a ceiling, and projects can impose lower limits.

Sources inspected (documentation pages only; NO live Groq API call):

* https://console.groq.com/docs/rate-limits
* https://console.groq.com/docs/api-reference
* https://console.groq.com/docs/projects

### Exact current request settings

`max_completion_tokens=2048` (unchanged, now a single named constant), no
`max_tokens`, no `response_format`, temperature 0.7, no tools, one HTTP POST per
turn, no automatic retries, HTTPX timeout 45s. Natural text plus optional validated
memory footer still uses that ONE call. Personality/history/recall/grounding and
the model/provider remain unchanged. Android's existing busy guard prevents a
second in-flight submission from that ChatState; failed drafts remain editable.
No extra hidden Groq call was found in this path. Cooldowns remain credential/model
scoped and process local; other workers/applications/project quotas cannot be
inferred from source inspection.

Groq documents max_completion_tokens as a generation cap. The inspected primary
docs do not establish the exact admission/reservation algorithm for this failed
request. Do not assert Groq charged the entire cap as actual generated usage.
An estimate plus cap is a planning budget, not measured tokenization or a hard
upper bound. UTF-8 byte counts alone are not token counts.

Offline synthetic real-chat pair, with personality and memory enabled:

| Quantity | First turn | Second turn |
| --- | ---: | ---: |
| Input UTF-8 bytes | 4756 | 4907 |
| Input estimate, chars/4 + chat overhead | 1201 | 1252 |
| Included history estimate | 0 | 20 |
| Configured output cap | 2048 | 2048 |
| Input estimate + output cap | 3249 | 3300 |

These are MOCK conversation budgets, not the user's first-turn values. Adding
both estimated full budgets yields 6549, below 8000. The supplied second-turn
4653-byte context likewise gives no evidence by itself to justify reducing the
cap. Actual Qwen counts may differ. A separate mock deliberately uses longer
history and a reservation-based limiter to show how an individually admissible
second request CAN be rejected with positive remaining TPM. This proves a
possible failure mechanism, not Groq's actual policy in the supplied case.

### Confirmed handling defect and focused repair

Two new regressions FAILED before the fix: when Retry-After was absent and the
provider advertised a wait in its error message, `safe_metadata` ignored that
wait unless a visible header counter reached zero. With the supplied full
header buckets it fell back to a one-second debounce. Also a TPM request larger
than positive remaining capacity was not matched to its reported reset. These
are real B7 handling defects; they do not identify the live quota window.

The repair parses ONLY a recognized quota declaration: fixed RPM/RPD/TPM/TPD/
ITPM/OTPM enum, numeric Limit/Used/Requested, and a bounded provider-specified
wait. It never returns/logs the raw error message, model/org identifiers, prompts,
memories or credentials. Retry-After remains authoritative. An explicit bounded
provider wait is next; otherwise a known reported TPM/RPD quota may use its
matching documented reset even if remaining is positive. RPM is NEVER assigned
the RPD reset. The existing bounded one-second local debounce remains only when
no trustworthy wait is available. No delay/retry loop or quota bypass was added.
During cooldown, no Groq call or memory write occurs; diagnostics clearly show
`outcome=cooldown` and no upstream status instead of inventing an upstream 429.

`B7 budget` metadata now logs correlated send/response/cooldown phases, the actual
configured completion cap, unset legacy max_tokens, heuristic input/system/history
tokens, heuristic input-plus-cap and actual numeric provider usage/headers when
returned. Actual usage on successful plain/footer replies is now logged too;
previously those numbers were not available in the successful-footer diagnostics.
The estimator explicitly identifies its method and is NOT used to drop history,
remove memory or reduce output quality. The 2048 cap was NOT changed.

Mocks cover full TPM/RPD headers with an RPM rejection, a token request exceeding
positive TPM remaining, two consecutive calls, wait/expiry, no automatic retries,
request budgets, private-data redaction, and unchanged committed memory/history.
Only temporary synthetic stores were used. Existing SQLite data, identity,
five levels, classification and API response shape were preserved.

Restart FastAPI in the same existing environment/database with
`B7_MEMORY_DIAGNOSTICS=1`; no Android reinstall is needed for this backend-only
repair. From the next normal failure, share ONLY its B7 provider line (including
reported_window/numbers when present), both turns' B7 budget send/response lines,
and correlated B7 context counts. Do not repeatedly resend during the advertised
wait or expose raw error messages. If reported_window is RPM or a project cap,
reducing output tokens will not address that limit. Change the cap only if actual
token/quota evidence justifies it. Real Pixel behavior is still unverified.

Final focused command:

```powershell
python -m pytest tests/test_token_budget.py tests/test_rate_limits.py tests/test_provider_diagnostics.py tests/test_main.py -q --tb=short
```

Result: **69 passed**, one existing FastAPI/Starlette httpx deprecation warning,
5.69 seconds. The two new wait-handling regressions failed before the repair;
no production token limit was lowered to make them pass. Full Python/Android
and real-device success are not claimed by this focused verification. No live
Groq API calls, user-memory modifications, architecture/provider change or
telemetry permission changes were made.
