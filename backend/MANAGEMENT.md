# Settings and memory management

The existing Android app now has six horizontally browsable destinations. This is
a functional Material 3 layout with basic system/light/dark colors, not a polished
visual redesign. The existing chat and Awake/Sleep notification behavior remain.

## What each destination does

| Destination | Implemented controls |
|---|---|
| Chat | Existing text chat, loading/errors, personality and behavior in actual requests |
| Memory | Separate L1–L5 collections, all-level search, counts, pages of 25, full detail/timestamps, text edits, manual level/activity changes, evidence/change history, individual/bulk/reset deletion, expired-data cleanup, JSON export |
| Personality | Existing four intensity controls and length, saved locally and optionally synchronized; custom instructions are visibly unsupported |
| Behavior | Natural style, optional follow-up frequency, verbosity override, recent-context retention; saved proactive preferences with scheduling explicitly unavailable |
| Voice & Vision | Saved future voice/speed preferences, current microphone permission status, disabled voice/screen/camera actions |
| Settings | Awake/Sleep, live system/light/dark appearance, backend URL, settings sync/load, storage/memory link, privacy information and Android permission settings |

Backend profile sync is explicit: preferences save on the phone immediately and
affect the next chat request even before sync. **Sync settings with backend** /
**Save / sync all settings** persists the profile in the existing device SQLite
database; **Load backend settings** explicitly replaces the local profile. Backend
fallback values apply to authenticated chat clients that omit per-request settings.
Backend addresses, OS permission grants, device secrets and Groq credentials are
not settings payloads. Failed sync does not pretend the server profile was saved.

Proactive enablement, teasing, frequency, quiet hours and daily limits are stored
preferences only. No timer, background scheduler, permission request, microphone,
screen capture or camera implementation was added. Their actual start actions are
disabled and labeled unavailable. Permission status refreshes when returning from
Android settings; screen sharing is correctly described as per-session consent,
not a permanent permission toggle.

## Private authorization and network use

Management endpoints require **Authorization: Bearer <secret>**, using the existing
random 256-bit per-backend device credential. `X-B7-Device-Token`, a public device
ID, an owner hash, or an ID in the body do not authorize management. Owners are
derived on the backend and never accepted as request parameters. Unknown/unregistered
secrets are rejected. `POST /device/register` idempotently enrolls possession of a
new random capability without sending a chat message or calling Groq. The Android
management worker handles enrollment before management actions.

This is secret-capability authorization, not account sign-in. Tokens are not stored
inside memory records or sent to Groq. Losing app data loses the credential; no
ownership of existing private data is guessed or reassigned. The native app keeps
credentials scoped to the backend URL and never sends them to a public HTTP host.

Management, registration and settings require HTTPS. To test with a phone and PC
on a trusted private LAN only, stop the existing backend with **Ctrl+C**. In that
same PowerShell terminal (preserving existing backend Groq environment variables):

```powershell
cd C:\Users\siri8\Desktop\B7\B7\backend
$env:B7_ALLOW_INSECURE_MEMORY_HTTP="1"
python -m uvicorn app.main:app --host 192.168.4.31 --port 8000 --no-proxy-headers
```

Set the Android backend URL to `http://192.168.4.31:8000`, then open **Memory** and
tap **Refresh**. Both devices must be on the trusted LAN. This binds only the
laptop's stated private interface; replace the address if the laptop's IP changes.
If Windows Firewall prompts, allow the selected Python interpreter only on the
trusted **Private** network profile. Do not disable the firewall globally.

The exact opt-in is **`B7_ALLOW_INSECURE_MEMORY_HTTP=1`** in the process starting
Uvicorn. A different terminal or an already-running server does not inherit a new
value. `.env.example` is documentation only: the backend does **not** automatically
load `.env`. Do not use `setx` or make this development exception machine-wide.
Android needs no credential reset or reinstall for this configuration change.

The opt-in still requires an actual RFC1918 private IPv4, private IPv6 ULA, or
loopback peer. Public, unspecified, documentation, and link-local addresses do
not qualify. Host, Forwarded, and X-Forwarded-For headers do not authorize LAN
access. `--no-proxy-headers` makes the direct-development server use the actual
socket peer/scheme, rather than trusting client-supplied forwarding headers.
This command is for a direct phone-to-laptop connection, not a reverse proxy.
Bearer authentication, device isolation, revision checks, and L5 confirmations
are required exactly as over HTTPS. Private responses remain `Cache-Control: no-store`.

To **disable** local HTTP management, stop Uvicorn with **Ctrl+C**, then restart
without the exception:

```powershell
Remove-Item Env:B7_ALLOW_INSECURE_MEMORY_HTTP -ErrorAction SilentlyContinue
python -m uvicorn app.main:app --host 192.168.4.31 --port 8000 --no-proxy-headers
```

HTTP Memory/Settings access should again return 403; existing data is retained.
For production, keep the variable **unset or `0`**, configure real HTTPS and
appropriate deployment access controls, and configure only genuinely trusted
TLS-proxy peers if using a reverse proxy. Never expose this development HTTP
exception publicly or copy it into a production service environment.

If chat works but Memory returns the HTTPS/trusted-LAN error, check the environment
in the terminal starting Uvicorn and restart from this checkout. HTTP 401 instead
indicates a device-secret authorization problem; enabling LAN HTTP does not bypass
it. A public/VPN client address remains denied even with the flag set.

## Memory policy and management semantics

All operations use `app/memory` and the same existing SQLite stores, not another
memory database. The global 1,000,000,000-byte quota and journal reservations still
apply. Usage shows the current device's bytes and shared backend capacity; it does
not reveal other devices' records or counts. Cold browsing/export remains possible
when unrelated files have exhausted write headroom. Writes fail without evicting
protected L4/L5 memories.

Search is bounded and parameterized, includes only non-expired entries, and treats
SQL/wildcard characters as literal text. Selecting a record loads its full text,
timestamps and evidence. Text edits preserve importance and record the prior text.
Credentials, including the current authorization secret, cannot be saved as facts.
Sensitive edits require a separate explicit checkbox; relevant stored facts can
later be sent to the cloud AI provider when answering a relevant query.

Edits/deletions carry an expected revision. Stale revisions receive HTTP 409 and
must be refreshed rather than silently overwriting newer text/level changes. Level
changes record source/destination/reason. Entering or leaving L5 requires an explicit
permanent-memory flag and an in-app confirmation dialog. Manual downgrades reset
old qualifying recurrence so a previously high-level record is not immediately
promoted by stale evidence. Normal automatic policies never promote to L5.

Individual deletion of L5, selected-level deletion including L5, and all-level reset
each require explicit confirmation. The dialog names the affected levels and calls
out permanent memory. Cancelling sends no mutation. L1–L3 cleanup never removes L4
or L5. Mutations advance the existing privacy epoch, cancel stale pending commands,
and clear Android outbound history/cache; old in-flight chat cannot resurrect or
relay a forgotten fact. The visible chat transcript is left intact. Settings persist
when memories are cleared. Independently exported copies remain user-owned copies.

Export uses a read-only SQLite snapshot and streams JSON through the backend and
Android's Storage Access Framework to a user-selected document. There is no copied
memory database or permanent export snapshot on the server. It includes the full
engine schema/evidence representation. Failed exports try to remove the newly
created document, including authorization failures before download. A long export
can hold a same-device read lock until the stream finishes; it does not hold the
global adapter lock for the duration of a slow network transfer.

## Conversation behavior and retention

Python generates behavior instructions. Natural style accepts short acknowledgments
without chaining questions; follow-ups can be never/rare/sometimes. A verbosity
override explicitly takes precedence over the Personality response length; choosing
`personality` restores the personality setting. `off` history also strips incoming
history on the backend, rather than relying only on a UI toggle.

Recent conversation retention is separate from structured L1–L5 memory:

- **Off:** no prior turns sent, no persistent cache.
- **Session:** at most eight recent turns in RAM, no disk history; default.
- **24h / 7d:** a confirmation dialog opts in to a small device-only cache of at
  most eight backend-approved recent turns, scoped to the backend address. The
  cache can restore context after restarting the app. Backend guards reject known
  credential/sensitive patterns but are not a complete sensitivity classifier.
  Expired turns are excluded and removed when the app next reads/updates history;
  no background deletion scheduler was added. Switching to Off/Session removes
  persistent history. An older backend that omits approval cannot populate it.

The UI keeps at most 200 visible session lines. It never puts the device bearer or
Groq key into history. Changing backend address discards in-flight results from the
old backend and loads only the new address's context. Changing retention while a
reply is in flight uses the latest saved policy before any cache write.

## Endpoint summary

| Method/path | Purpose |
|---|---|
| POST `/device/register` | Idempotent private-capability enrollment over trusted transport |
| GET / PUT `/settings` | Device-scoped validated profile |
| POST `/memory/search` | Level/query/pagination; no owner parameter |
| GET `/memory/storage` | Own usage, shared used bytes and cap |
| GET `/memory/export` | Stream complete live memories/evidence as JSON |
| GET `/memory/{id}` | Own live record only |
| PUT `/memory/{id}` | Exactly one revision-checked text/level/activity change |
| DELETE `/memory/{id}` | Confirmed, revision-checked deletion; explicit L5 flag |
| POST `/memory/delete-levels` | Confirmed selected levels or all levels |
| POST `/memory/cleanup` | Purge expired L1–L3 only |

## Verification

Backend: `python -m pytest -q` from `backend`.

Android from `android` with the existing Gradle/JDK setup:

```powershell
gradle :app:testDebugUnitTest :app:assembleDebug :app:assembleDebugAndroidTest :app:lintDebug
```

JVM tests cover all six navigation destinations, complete settings persistence and
server JSON round-trip, default migration, validation, L5/bulk-deletion payloads,
retention opt-in/TTL/scoping, and refusal to send secrets over public HTTP.

Compose instrumentation tests cover navigation to the actual screens, visibly
disabled unavailable actions, and cancellation of permanent-memory bulk deletion.
Run `gradle :app:connectedDebugAndroidTest` on a disposable API 33+ emulator/test
profile with notification permission already granted. The tests point the app at
loopback port 1, never call a real backend, and back up/restore app preferences.
They skip if notification permission is absent rather than silently granting it.
Compilation of the test APK is not an executed UI test. With no connected Android
device these tests cannot run; a phone/live-Groq check also remains separate.
