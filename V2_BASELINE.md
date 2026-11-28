# B7 v2 baseline

The `android-v2` worktree starts at the annotated `v1.0.0` tag, commit
`991a254ce747d8369057996d6203103bec419f35`. Its parent is the existing GitHub
`main` commit `0ddc9ef78aacf3d3ada13cdc05314b304648f7ad`. The staged scan read all
76 blobs, matched them byte for byte against the source, and reported zero
findings and zero ignored files in the index. GitHub's `android-v1` branch and
annotated `v1.0.0` tag were verified to resolve to this commit. The existing
`main` and `master` branch tips were verified separately.

## Existing architecture

- Jetpack Compose presents Chat, Memory, Personality, Behavior, Voice & Vision,
  and Settings. `ChatState` handles the asynchronous request and failed draft.
  `HistoryCache` stores the last eight backend-approved messages when 24-hour or
  7-day retention is selected. The default `session` mode ends with the process.
- FastAPI assembles the user turn, bounded history, personality, and remembered
  context. `provider.complete` makes one Groq call for an ordinary turn. The
  reply is text with an optional memory footer. The adapter distinguishes quota,
  timeout, transport, and malformed-response errors and uses a local cooldown.
- `ChatMemory` coordinates authenticated device scopes, explicit commands,
  contextual references, and automatic decisions. `MemoryStore` uses SQLite
  transactions, retention and recurrence policies, and a shared storage budget.
  Management already exposes browse, search, edit, delete, and export. L5 has
  explicit consent paths. Preserve existing databases, identity derivation,
  and management contracts through the upgrade.

## Reproduced on the v1 baseline

| Check | Observed result |
| --- | --- |
| Valid fenced-code reply without a memory footer | Provider adapter rejects it as `structured_json`. |
| Simulated SQLite error during memory preparation on a normal chat | FastAPI returns 503 with zero provider calls. |
| Simulated SQLite error in finalization after an otherwise valid reply | FastAPI returns 200 with the conversation reply replaced by a memory error. |
| Valid short reply after a successful write | The history eligibility check raises `ValueError` and returns 500 after the SQLite commit. |
| `I've been really interested in astronomy lately.` | The evidence gate returns zero eligible facts. A simpler `I am interested in astronomy.` produces one. |
| Paraphrased recall using carpentry for a saved woodworking interest | SQLite recall returns zero facts. |
| Failed individual deletion | The record remains, but the opt-out and epoch change have already committed. |
| Cleartext private chat and settings with LAN opt-in disabled | Chat returns 200 while settings returns 403. |
| Phase 1 focused offline baseline | 58 tests and 40 subtests passed, with one Starlette warning about its httpx TestClient dependency. The whole backend collected 481 tests. |

Production chat currently limits autonomous promotion to L3, even though the
store already implements conservative L4 recurrence and feedback rules. Recall
uses lexical and category scoring. `ChatState` adds a save badge for every
receipt. A response in flight can repopulate history after a clear, and
switching backends can lose the pending draft. The server history cap and the
display or persistence needs of a longer conversation should be treated
separately. The Android notification is a status
shortcut with a Sleep action. Voice and screen sharing remain unavailable.

## Implementation sequence after the checkpoint

1. Fix reply parsing and isolate optional memory errors from conversational
   replies. Verify failed drafts, request counts, and cooldown behavior.
2. Broaden evidence grounding and context-aware retrieval while retaining
   conservative validation, protected L5 consent, and atomic device-scoped writes.
   Exercise multi-day promotion and conflicting preferences with disposable data.
3. Reuse the working Compose view models and management actions in the new UI.
   Separate conversation restoration from the bounded provider context and make
   automatic memory activity visible in Memory controls.
4. Verify long conversations and restart, error, storage, transport, accessibility,
   and settings behavior. Run the complete Python suite, Android unit tests, lint,
   and the debug build with the telemetry block in place. Leave Pixel installation
   and real-provider verification distinct from mocked results.

## Phase 2 worktree

- The reply parser preserves fenced Markdown and keeps actual memory footers
  out of displayed replies. Optional storage failure drops unverified history
  and memory context. Explicit memory commands still require storage. An outage
  cancels pending confirmation in the affected conversation. Replies already
  generated with private context still require a verified privacy epoch.
- The private transport rule now covers chat with a device token, registration,
  management, and settings. Existing LAN users must explicitly set
  `B7_ALLOW_INSECURE_MEMORY_HTTP=1` on the trusted development backend.
- Management mutations now update SQLite records and the privacy epoch in a
  single transaction. Individual deletions include the opt-out in that
  transaction. A rollback preserves the prior record and epoch.
- Chat snapshots the selected conversation when sending. A history clear
  invalidates in-flight replies. Switching backends keeps drafts scoped to the
  original address. The optional transcript cache can restore up to 200
  messages or 256 KiB after renewed 24h or 7d consent. Existing consents keep
  their eight-message limit. Provider requests still include up to eight history
  messages.
- The evidence gate recognizes more natural interest phrasing with verbatim
  evidence and the existing validation policy. General synonym recall remains
  an expected failure in the carpentry/woodworking test. No topic-specific
  synonym mapping was added.

The isolated handler checks passed at 10, 25, and 50 turns with synthetic
provider responses and history both on and off. Standalone transport policy
and rollback probes used synthetic requests and a disposable SQLite database.
Python syntax and Git whitespace checks passed. These checks do not verify
the FastAPI integration suite or an Android build.

The full local Phase 2 verification reported 513 Python tests passed, one
expected failure for synonym recall, and 40 subtests passed. Android
`testDebugUnitTest`, `lintDebug`, and `assembleDebug` succeeded. The runs
reported one non-blocking Kotlin nullability warning and one Python
deprecation warning. APK installation and Pixel verification remain pending.

The Phase 2 candidate review covered 23 source, test, and documentation files.
It found no database files, binary artifacts, or credential additions. The
credential-pattern scan matched one unchanged URL fixture for rejected backend
addresses. Its user, password, and host are placeholders.

## Verification on the laptop

The managed Python and Gradle launchers were interrupted by Auto-review after
an attempted connection to `dc.services.visualstudio.com`. Keep that
telemetry block enabled. Run these commands from a local PowerShell window
with the project test dependencies and Android SDK already installed.

```powershell
Set-Location 'C:\Users\siri8\Desktop\B7\B7-v2\backend'
$env:GROQ_API_KEY = ''
$env:PYTHONPATH = 'C:\Users\siri8\Desktop\B7\B7\backend\.test-packages'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:B7_MEMORY_DIR = Join-Path $env:TEMP ('b7-phase2-' + [guid]::NewGuid().ToString('N'))
& 'C:\Users\siri8\AppData\Local\Programs\Python\Python313\python.exe' -m pytest -q --tb=short
if ($LASTEXITCODE -ne 0) { throw 'The full Python suite did not pass.' }
```

```powershell
Set-Location 'C:\Users\siri8\Desktop\B7\B7-v2\android'
$env:JAVA_HOME = 'C:\Program Files\Java\jdk-21'
$env:ANDROID_HOME = 'C:\Users\siri8\AppData\Local\Android\Sdk'
$gradle = 'C:\Users\siri8\.gradle\wrapper\dists\gradle-8.11.1-bin\bpt9gzteqjrbo1mjrsomdt32c\gradle-8.11.1\bin\gradle.bat'
& $gradle --offline --no-daemon --no-scan --console=plain :app:testDebugUnitTest :app:lintDebug :app:assembleDebug
if ($LASTEXITCODE -ne 0) { throw 'The Android verification tasks did not all pass.' }
Get-Item '.\app\build\outputs\apk\debug\app-debug.apk'
```

The Pixel acceptance test uses the debug app and a
development backend with a separate memory directory. Confirm a fenced reply,
retry a failed send, and restart after choosing 24h or 7d retention. Verify the
restored transcript, a visible L1 record for a useful fact, and L5 consent
before any permanent write.

## Phase 3 semantic memory

Full local verification reported 525 Python tests passed, 40 subtests passed,
and one existing deprecation warning. Android `testDebugUnitTest`,
`lintDebug`, and `assembleDebug` succeeded.

- The model selects meaningful facts in its existing chat footer. A candidate
  can use natural fragments or unfamiliar phrasing. Python still requires a
  complete, verbatim clause from the current user message, applies local
  privacy checks, and validates category, ownership, and revisions before
  writing. The model cannot give itself write, deletion, or L5 authority.
- When the first recall has no result, the model can suggest up to three
  short search phrases alongside NONE. Python uses these for a second local
  lookup in the same device's store. It appends up to three verified matches
  to the existing reply. No second provider request is made. The model
  cannot incorporate a fallback result into the prose it already generated.
- Ambiguous corrections still require an explicit target. Equivalent
  paraphrases are not universally deduplicated. Automatic L4 promotion uses
  the store's existing positive-feedback and cross-day recurrence rule.
  There is no new client feedback control. L5 still requires explicit consent.

Use the Python PowerShell setup above, then run the focused checks below.
They use synthetic responses and disposable memory stores.

    python -m pytest tests/test_autonomous_memory.py tests/test_emerald_memory.py tests/test_memory_decisions.py tests/test_text_memory_boundary.py tests/test_response_contract_regression.py tests/test_memory.py tests/test_chat_memory.py -q --tb=short

The carpentry and bicycling cases must recall woodworking and cycling after
the backend state restarts and chat history is empty. A different device or
an expired entry must produce no recall. A malformed footer or SQLite lookup
error must preserve the original conversational response.
