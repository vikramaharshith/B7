# B7 Phase 5A phone-owned memory

## Data paths

- The Pixel owns all five memory collections. Android uses SQLite in the app's
  private no-backup directory. Android Keystore holds independent AES-256-GCM
  and HMAC-SHA-256 keys. Unique IVs and the row ID bind each encrypted payload.
  SQLite contains ciphertext for messages, categories, provenance, aliases and
  evidence. Numeric IDs, levels, expiration, counts and blind-index patterns
  remain observable to someone with raw database access. These keys are
  scoped to the installed app and its Android profile.
- A normal chat sends at most three locally ranked, non-sensitive relevant
  records over authenticated HTTPS, each at most 500 UTF-8 bytes. Debug LAN
  HTTP chat sends no saved-memory projection. The existing personality, Groq model,
  and plain conversational reply plus optional memory-footer protocol remain.
  Python validates its model's structured proposals and returns them separately.
  Android checks the exact user evidence, revisions, local scope, duplicates,
  sensitivity and consent before committing. On-device edit, delete and L5
  consent actions still work in airplane mode. If the model returns related
  search phrases, Android searches and displays those matches without a second
  inference request or uploading the newly found records.
- L1 expires after 24 hours, L2 after 7 days, and L3 after 90 days of inactivity.
  L2 and L3 require separate UTC days and conversation contexts, using the
  existing 2/7 qualifying recurrence thresholds and 12-hour/14-day spans. L4
  requires 15 such observations across at least 60 days and positive feedback
  in the Memory detail screen. L4 and L5 have no expiration. L5 requires a
  local explicit confirmation. Retention cleanup only removes L1–L3.
- The disk budget is 1,000,000,000 bytes including rollback headroom. The
  main SQLite file can grow to about 490 MB so a large atomic write and its
  rollback journal fit under that budget. The UI reports actual allocated
  bytes. SQLite refuses writes that exhaust that headroom. A large legacy
  store or individual record may not fit. Import then rolls back, keeping the
  original on the backend. The portable record limit is about 8 MiB.
- Android history stays separate. Changing the backend URL switches chat history
  and the connection credential, but keeps the same local memory. The server does
  not retain phone-mode records on disk or treat model output as a save receipt.

## Migration on the Pixel

1. Keep the installed app, its signing key, the exact original backend URL,
   and the legacy database directory. Stop the backend normally. Make a
   private copy with the [SQLite snapshot tool](DEPLOYMENT.md#migrate-existing-sqlite-memory)
   first. Use the original backend directory for migration, without renaming
   or moving it.
2. Restart the updated Python backend at the original URL with its same
   existing data path. Set `B7_PHONE_MEMORY_ONLY=0` on this **migration source**.
   For a development LAN URL use a debug build, trusted private Wi-Fi, and the
   existing explicitly enabled LAN exception. Use HTTPS for remote access.

   ```powershell
   # In the B7-v2 backend folder, with the original B7_MEMORY_DIR still set
   # (or unset if the original backend used the default .memory-data).
   $env:B7_PHONE_MEMORY_ONLY = '0'
   # For a trusted private-LAN debug test only:
   $env:B7_ALLOW_INSECURE_MEMORY_HTTP = '1'
   python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

3. Build the same Android variant and install the update over the current app
   using the same signing key and application ID. Keep app data. Open **Memory
   → Storage & actions → Import from current backend** before saving new
   local memories. Check that the displayed count and samples spanning L1–L5
   match. Verify at least one known ID, expiration time, and L5 history in the
   detail page. The request uses the current URL's original device credential.
   The response is a versioned, owner-bound, read-only snapshot. The phone
   imports into an unused store in one transaction, or imports nothing.
4. Put the phone in airplane mode, force-stop and reopen B7, then browse and
   search for an imported record. Try an explicit non-sensitive local save.
   Verify “Always remember that” leaves L5 unchanged until you confirm in the
   same conversation, and a confirmed L5 record remains through an app restart.
5. Turn connectivity back on. Use a fresh conversation to recall an imported
   fact and a paraphrase. Verify an unrelated question brings in no matching
   saved fact. Check a correction first in Chat then in Memory. If an AI
   backend is already authorized for testing, send a harmless personal fact
   and check L1 for a grounded automatic save. Keep the existing no-live-call
   restriction until separately authorized.
6. When you later switch to a new enrolled HTTPS backend, turn off Wi-Fi and
   repeat the save, recall and restart checks over cellular. Restart the
   backend and confirm the Pixel still has the same record IDs and levels.

## Check that the Pixel is reaching the updated backend

If chat reports `phone_memory: unsupported field`, the address in Android
Settings is reaching a build that predates the phone-memory protocol. A generic
200 from `/health` also occurs on older builds.

1. Stop the old Uvicorn session normally if one is running. In PowerShell, use
   the existing backend environment so the memory directory and provider
   configuration stay the same. Launch from the **B7-v2** backend folder:

   ```powershell
   Set-Location 'C:\Users\siri8\Desktop\B7\B7-v2\backend'
   python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

   Keep the existing trusted-LAN opt-in only if you already use private-LAN
   HTTP for debug testing. Leave production on HTTPS. Keep
   `B7_PHONE_MEMORY_ONLY=0` on a legacy migration source. Both deployment
   modes accept the new phone-memory payload.
2. In the Pixel browser, open the exact backend address shown in Android
   Settings with `/health` appended. Check for `"phone_memory_protocol": 1`
   in the JSON. This check makes no AI request. The already-installed
   phone-memory APK can connect once it reaches this backend.

## Production stateless mode

The Docker image now defaults to `B7_PHONE_MEMORY_ONLY=1`. Do not mount a
memory volume for normal production. Keep `B7_PRODUCTION=1`, the exact
`B7_PUBLIC_HOST`, and `B7_ALLOWED_DEVICE_OWNERS` for the enrolled app.
Keep `B7_ALLOW_INSECURE_MEMORY_HTTP=0` and store Groq credentials only
in the backend's secured variables. Follow the dedicated ingress, HTTPS,
and enrollment setup in [DEPLOYMENT.md](DEPLOYMENT.md), skipping volume
creation and cloud database restore. Keep any legacy source off the public
internet. Cloud code still receives bounded chat context at request time.

## Backup, recovery and rollback

- **Export JSON** remains available for inspection. **Create recovery file**
  produces a portable file including IDs, retention, levels, activity and
  evidence. Both exports are readable. Select a private destination and
  keep backups encrypted outside B7. Test **Restore recovery file** into
  an unused store before relying on the backup. Use Android OS test profiles
  or a spare device for the restore test. Uninstalling B7 or clearing its
  data may destroy the on-device database and Keystore keys.
- Source or backup opt-outs that cannot be translated safely between keys
  pause automatic saving on the destination. They do not re-create forgotten
  records. Leaving automatic saving paused preserves that boundary. The UI
  explains the effect and asks before allowing resumption. Individual
  deletes and corrections in the current installation maintain local
  blind-index suppression.
- If import is interrupted, wrong-owner, too large, or truncated, keep the
  original backend files and retry on the same unused phone store. A second
  successful import or an import over an already used store is rejected.
  Side-by-side merge is intentionally unsupported because of potential ID,
  duplicate and L5 conflicts. If returning to the old APK/backend, retain
  the phone's recovery file first. The old backend backup does not contain
  changes made on the phone after migration.

## Local verification

Use the [PowerShell verification commands](DEPLOYMENT.md#verify-locally-before-provisioning)
with the telemetry block still in place. The focused Python command
is `python -m pytest tests/test_phone_memory.py tests/test_deployment.py tests/test_management.py -q`.
The Android JVM tests use mock data. For native Keystore and SQLite on a
connected test device, run the existing Gradle executable with
`--offline --no-daemon --no-scan connectedDebugAndroidTest "-Pandroid.testInstrumentationRunnerArguments.class=com.b7.companion.PhoneMemoryStoreTest"`.
Those tests use dedicated random test database names and keys.
