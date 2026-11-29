# B7 · Prototype 0.1

Android-first, notification-oriented AI companion. Android UI in Kotlin; intelligence in Python.

## Included now
- Minimal Android chat UI with Wake/Sleep switch and settings for the backend address
- A basic Awake status notification with a Sleep action (not a permanent background service)
- Python FastAPI `/chat` and `/health` endpoints
- Default no-key demo mode; optional GroqCloud Qwen3.8 27B integration
- Backend tests and guidance for Pixel testing
- Chat loading indicator, concise errors, retryable drafts, and a visible demo label
- In-flight chat survives activity rotation; failed sends are excluded from AI history
- Separate Python personality and Groq-provider modules; no new Android runtime dependencies
- Saved personality controls: humor, sarcasm, friendliness, directness, and response length
- Five-level SQLite memory engine connected to chat with bounded recall, conservative extraction, explicit commands, and isolated device stores
- Six in-app destinations: Chat, Memory, Personality, Behavior, Voice & Vision, Settings
- Five-level memory browsing, search, details, edits, confirmed level changes/deletion, and streaming JSON export
- Persistent appearance/behavior/future-feature preferences and private settings synchronization

## Not implemented yet
- Notification direct reply, Talk, screen sharing, Quick Settings tile
- Proactive scheduling/messages, voice, screen sharing, camera (preferences/status are visible; actions are disabled)
- Account sign-in, hosted production backend, production APK, app store release

## Start the Python backend (Windows PowerShell)

```powershell
cd backend
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt pytest
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

With no `GROQ_API_KEY` it runs a demo. For AI, set the key **only on the backend** before running:

```powershell
$env:GROQ_API_KEY="YOUR_KEY"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Check `http://127.0.0.1:8000/health`. Run tests via `python -m pytest -q`.

`.env.example` is a reference; this app reads environment variables and does not
automatically load a `.env` file. Optionally set `$env:GROQ_MODEL` on the backend
to override the default model. A blank or whitespace-only key keeps demo mode.

## Open on Android

1. Open the `android` folder as a project in Android Studio.
2. If prompted, install Android SDK 35 and JDK 17.
3. This source archive may not include the Gradle wrapper binary. If needed, run `gradle wrapper --gradle-version 8.11.1` with a local Gradle installation or let Android Studio configure a compatible Gradle wrapper.
4. Enable **Developer options → USB debugging** on the Pixel 10 Pro XL. Connect via USB and Run the `app` configuration.
5. Put laptop + phone on the same Wi-Fi. In Windows PowerShell, run `ipconfig`; get the PC's Wi-Fi IPv4 address.
6. Open B7 → Settings and replace the sample backend URL with `http://YOUR_PC_IP:8000`, then Save. Permit Python through the Windows private-network firewall if prompted.
7. Switch B7 to Awake and send a text message.

Chat with a device token and private management require HTTPS. For testing only on a trusted private LAN, set
`$env:B7_ALLOW_INSECURE_MEMORY_HTTP="1"` **on the Python backend** before starting
Uvicorn. Both routes still refuse public client addresses over HTTP. Android refuses
to send its private credential over public HTTP. Neither the app nor these
instructions require a Groq key on the phone.

See [Settings and memory management](backend/MANAGEMENT.md) for the functional
controls, device authorization, retention behavior, export, and verification steps.

For deployment independent of a laptop, see the [cloud deployment guide](backend/DEPLOYMENT.md)
for Railway setup, HTTPS enrollment, SQLite migration, backups, and rollback.
For Android-local memory and migration without cloud storage, see
[Phone-owned memory](backend/PHONE_MEMORY.md).

Use the backend's base address, such as `http://192.168.1.20:8000`, without
`/chat` or `/health`. Save validates and persists it; unsaved edits do not change
the active connection. On a physical phone, `localhost` refers to the phone,
so use the PC's LAN address. The PC backend must stay running during testing.

## Verify text chat

- Backend: `cd backend`, then `python -m pytest -q` (requires the packages above).
- Android: from `android`, run `gradle :app:testDebugUnitTest :app:assembleDebug :app:lintDebug`
  using Gradle 8.11.1 and JDK 17. If the project has a generated wrapper, use
  `.\gradlew.bat` in place of `gradle`.
- Local JVM chat tests exercise HTTP/JSON against a loopback test server; their
  JUnit and JSON dependencies are test-only and do not increase APK size.
- Phone smoke test: save the PC address, wake B7, and send a message without a
  key. Confirm the demo reply and demo label. Stop the backend, send again,
  and confirm the concise error and restored draft. Restart the backend and
  resend. With a backend key, confirm real replies and a follow-up that uses
  recent context. Rotate during a request and check that it completes once.
- Check Settings and Awake/Sleep, including the notification's Sleep action.

## Personality

In Settings, each tone slider ranges from 0 (lowest) to 4 (highest). Defaults:
humor 2, sarcasm 1, friendliness 3, directness 3, and concise responses.
Changes save automatically on the phone and apply to the next message, including
follow-ups in an existing conversation. Length choices are concise, balanced,
and detailed; asking for more detail or a step-by-step explanation overrides the
default. Python generates all personality instructions. Demo mode remains a
connectivity echo, not an AI-generated personality preview.

The optional `/chat` request field is:

```json
"personality": {
  "humor": 2,
  "sarcasm": 1,
  "friendliness": 3,
  "directness": 3,
  "response_length": "concise"
}
```

Older requests without this field use the defaults; partial settings are accepted.
Invalid values and unknown personality fields return HTTP 422. The response stays
`{"reply": "...", "mode": "demo"}` or `{"reply": "...", "mode": "groq"}`.
Longer answers have a 2,048-token generation budget. The phone displays complete
replies but sends at most 8,000 Unicode characters per recent history entry.
The latest eight entries are sent; this is session context, not persistent memory.

Run personality and request compatibility tests without extra test dependencies:
`python -m unittest discover -s tests -p test_personality.py -v` from `backend`.
The full suite still runs with `python -m pytest -q` when pytest is installed.

## Security / platform limitations
- B7's HTTP cleartext exception is **development-only** and unsafe on untrusted networks. For public deployment, use HTTPS, authentication, secure server storage, rate limits, and turn off cleartext.
- Never put API keys in Android source, Git, APKs, or public backend URLs.
- The Awake notification does **not** create a continuously running background service; Android may dismiss/restrict it. This prototype does not promise perpetual availability.
- No microphone, screenshot, camera, or phone-control permissions are requested. Screen viewing and voice require separate explicit permissions in later milestones.
- Chat transcripts stay in volatile UI memory. Only selected non-sensitive facts enter SQLite memory; see [memory documentation](backend/app/memory/README.md) and [chat integration](backend/CHAT_MEMORY.md).
- Your personal computer is acting as the **temporary prototype backend**, not the eventual cloud host. Deploy FastAPI to a proper cloud service in a future phase.
