# B7 agent instructions

- B7 is a **read-only**, text-first, Android AI companion optimized for Pixel 10 Pro XL.
- Python-first for backend, personality, verification, memory, tests. Kotlin for Android UI and OS APIs.
- Minimal energy, RAM, permissions, dependencies, network usage and UI clutter.
- Never put Groq credentials on the Android device or commit secrets.
- Never add phone automation. Camera/mic/screen capture must be user-initiated and stoppable.
- Future memory: SQLite, shared 1 GB local cap, L1 24h, L2 7d, L3 90d, L4 indefinite AI-managed, L5 explicitly user-confirmed; cross-day recurrence only.
- Implement one requested feature at a time; run relevant tests; report honest limitations.
- Current version is a foundation prototype, **not** a fully capable B7 release.
