# B7 v2 cloud deployment

## Render Free

Use a dedicated **Free** Render Web Service. Render documents that its load
balancer redirects public HTTP to HTTPS, terminates TLS, and forwards HTTP to
the app's non-public bound port. Free web services cannot receive private-network
traffic. B7 relies on that boundary in Render mode. It checks the actual
non-loopback internal socket peer, the exact platform hostname, and one
`X-Forwarded-Proto: https` value. All private requests still require an enrolled
device token. Uvicorn's general forwarded-header parsing is disabled.

Use this profile only on Render Free. Revisit ingress before changing plans,
adding other routes to the origin, or using a custom domain. Public HTTP is
handled by Render's HTTPS redirect. B7 also rejects direct HTTP from public
and loopback peers even when forwarding headers are supplied.

| Render field | Value |
| --- | --- |
| Service | Web Service, Python, Free, Virginia |
| Source | `vikramaharshith/B7`, branch `android-v2` |
| Root directory | `backend` |
| Build command | `pip install -r requirements.txt` |
| Start command | `python -m app.serve render` |
| Health check path | `/health` |
| Persistent disk | None |

Set `B7_PRODUCTION=1`, `B7_INGRESS=render-free`, `B7_PHONE_MEMORY_ONLY=1`,
`B7_ALLOW_INSECURE_MEMORY_HTTP=0`, and `B7_MEMORY_DIAGNOSTICS=0`. Leave
`B7_PUBLIC_HOST` unset to use Render's `RENDER_EXTERNAL_HOSTNAME`; an explicit
value must match it. Render supplies `PORT` and `RENDER=true`. Leave
`B7_MEMORY_DIR` unset. Set `B7_ALLOWED_DEVICE_OWNERS` to the fingerprint from
**Prepare HTTPS enrollment** on the Pixel for the actual HTTPS origin.
An unset allowlist denies chat. Set `GROQ_API_KEY` in Render's environment
when enabling live AI. Leave it unset for the first demo smoke test.

Once a deploy is authorized, verify `GET /health` includes
`"phone_memory_protocol": 1`, public HTTP redirects to HTTPS, and
unauthenticated HTTPS `POST /chat` returns 401. Then confirm an enrolled
Pixel can chat in demo mode before adding a key. If HTTPS chat returns 403,
verify the instance's raw ingress peer, forwarded scheme and settings with
sanitized metadata. Keep the security checks enabled. Free services can
take about a minute to wake after inactivity.

### Diagnosing a Render chat 403

#### Authenticated gateway for a loopback origin

If Render reports `socket_peer_loopback`, use the Worker in
`backend/render-gateway` on Cloudflare's Free plan. The public entry point is
the Worker's HTTPS `workers.dev` URL. It forwards only `GET /health` and
`POST /chat` to the fixed HTTPS Render origin, strips incoming origin and
forwarding headers, and adds a private credential. Render checks that
credential before device enrollment and accepts its loopback origin hop
only with that proof. Public Render chat requests without proof fail with
403 even if they carry a valid device token. The public health route remains
available. Use this route only if you are comfortable with Cloudflare
processing the HTTPS requests in front of Render.

1. From `backend/render-gateway`, run `npx wrangler login` then
   `npx wrangler deploy` in your Cloudflare Free account. If you use a
   different Render service, update the fixed HTTPS origin in `worker.mjs`
   before deployment.
2. Generate a separate random key with
   `python -c "import secrets; print(secrets.token_urlsafe(32))"` in a private
   terminal. Enter it into the interactive `npx wrangler secret put B7_RENDER_ORIGIN_KEY`
   prompt and set the same value in Render's environment as
   `B7_RENDER_ORIGIN_KEY`. Keep it out of Git, logs and the Pixel. Keep the
   other Render production variables and the Render origin hostname in place.
3. Prepare HTTPS enrollment in the Pixel app for the **Worker URL**. Set
   `B7_ALLOWED_DEVICE_OWNERS` in Render to that URL's fingerprint and save
   the Worker URL in the app. The Worker sends the existing device-token
   header through to Render, and Render still rejects unknown devices.
4. With the Groq key unset for a demo smoke test, check `/health` and send
   an empty unauthenticated JSON POST to `/chat` on both URLs. Expect 403
   on Render and 401 on the Worker. Then verify enrolled chat via the Worker.

[Worker public URLs](https://developers.cloudflare.com/workers/configuration/routing/workers-dev/) ·
[Worker secrets](https://developers.cloudflare.com/workers/configuration/secrets/)

#### Inspect the current Render listener

Set `B7_RENDER_INGRESS_DIAGNOSTICS=1` on Render and run the revision containing
this diagnostic. Leave the existing production, enrollment, and HTTPS settings
in place. Use a request with no credentials or chat content so FastAPI cannot
start inference. In PowerShell:

```powershell
curl.exe -i --max-time 100 --json '{}' https://b7-backend.onrender.com/chat
```

Match the `X-B7-Request-ID` response header with the
`b7_render_chat_denied` line in Render application logs. It contains only
the request ID, status, and first failed check.

| Status / check | Meaning |
| --- | --- |
| 403 / `host_*` | The origin request's Host was missing, duplicated, or did not match Render's configured hostname. |
| 403 / `socket_peer_loopback` | The origin socket peer was loopback. A public HTTPS request can reach this check after TLS termination. |
| 403 / `socket_peer_*` | The actual socket peer was absent or outside the accepted Render ingress boundary. |
| 403 / `forwarded_proto_*` | The checked peer passed, but the forwarded scheme was missing, ambiguous, or different from `https`. |
| 403 / `route_forbidden_after_ingress` | Ingress and enrollment passed. The endpoint rejected the request afterward. |
| 401 / `device_token_missing` | The unauthenticated probe passed the HTTPS gate. Confirm the Pixel uses the same URL and check enrollment separately. |
| 401 / `device_token_invalid`, `device_token_duplicate`, `enrollment_allowlist_empty`, or `device_not_enrolled` | Enrollment failed after the HTTPS gate passed. |

Share only the status and check code. Remove the diagnostic variable or set
it to `0` after the probe. Keep `B7_MEMORY_DIAGNOSTICS=0`.

If a public HTTPS probe returns `socket_peer_loopback`, the current Render
profile will deny private requests on that ingress path. Keep proxy-header
parsing disabled. Ask Render Support whether the platform exclusively controls
that loopback connection to the application port for this Free service, and
which inbound scheme signal the edge sets and protects from caller-supplied
values. Supply the UTC timestamp and Render's response `Rndr-Id` for the
unauthenticated probe. Render documents `Rndr-Id` for request tracing. Its value
is not a verified proxy credential. Any change to the loopback policy depends
on establishing a trusted origin boundary for this service.

[Render Web Services](https://render.com/docs/web-services) ·
[Free services](https://render.com/docs/free) ·
[Platform variables](https://render.com/docs/environment-variables)

## Railway and legacy storage

Phase 5A runs with phone-owned memory by default. It needs no Railway
volume. Follow the production configuration and cutover in
[PHONE_MEMORY.md](PHONE_MEMORY.md). The volume procedures below apply only
to a legacy backend deliberately run with `B7_PHONE_MEMORY_ONLY=0`.

## Hosting decision

Use **one Railway Hobby service and one volume**. The existing FastAPI service
keeps its Python logic and its per-device SQLite databases. B7's shared
1,000,000,000-byte memory cap stays in effect independently of the volume size.
Use the default 5 GB Hobby volume at `/data` to leave room for journals,
imports and backups. Railway meters the storage used.
Railway volume services run with one replica and may briefly go offline during
a deploy. Schedule updates accordingly.

| Platform | Persistence and cost |
| --- | --- |
| Railway Hobby | $5/month minimum, applied to usage. Current published rates are $10/GB-month for RAM, $20/vCPU-month, $0.15/GB-month for volume data, and $0.05/GB for egress. For illustration, averages of 150 MB RAM and 0.05 vCPU, with 1 GB of volume data and 1 GB egress, are about $2.70 of metered usage before the $5 minimum. Sustained usage, backups, and optional services can raise the bill. Free-plan volume capacity is below B7's budget. |
| Google Cloud Run | The instance filesystem is ephemeral. Cloud Run plus Cloud SQL would require a database port and a separate backup plan. For comparison, a shared-core Cloud SQL instance at $0.0105/hour costs about $7.67 per 730-hour month for the instance alone, before disk, backups, and Cloud Run usage. Check the selected region and availability. |

Check prices and set spending alerts before approval. Groq usage has separate
limits and any Groq charges are separate. References [Railway pricing](https://docs.railway.com/pricing/plans),
[volume limits](https://docs.railway.com/volumes),
[Railway backups](https://docs.railway.com/volumes/backups),
[Cloud Run filesystem](https://cloud.google.com/run/docs/container-contract#filesystem),
and [Cloud SQL pricing](https://cloud.google.com/sql/pricing).

## Verify locally before provisioning

From the `B7-v2` worktree in PowerShell, use an existing Python installation
with the backend requirements and pytest. Keep the existing telemetry network
block in place.

```powershell
$b7Root = (Get-Location).Path
Set-Location (Join-Path $b7Root 'backend')
$env:B7_PRODUCTION = '0'
$env:B7_MEMORY_DIR = Join-Path $env:TEMP ('b7-cloud-tests-' + [guid]::NewGuid())
Remove-Item Env:GROQ_API_KEY -ErrorAction SilentlyContinue
python -m pytest tests/test_deployment.py tests/test_management.py -q
python -m pytest -q

Set-Location (Join-Path $b7Root 'android')
$env:JAVA_HOME = 'C:\Program Files\Java\jdk-21'
$b7Gradle = Get-ChildItem "$env:USERPROFILE\.gradle\wrapper\dists\gradle-8.11.1-bin" -Filter gradle.bat -Recurse |
    Select-Object -First 1 -ExpandProperty FullName
& $b7Gradle --offline --no-daemon --no-scan testDebugUnitTest lintDebug assembleDebug assembleRelease
```

Use Android Studio with its installed Gradle and SDK if those cached paths
differ. Use a separately opened PowerShell session when starting a real
backend so the temporary test memory path is never used for personal data.

## Bring up a fresh service after approval

1. Take an offline LAN backup first if you plan to keep existing memories.
   Follow the next section before switching the Pixel. Commit and scan the
   reviewed `android-v2` deployment changes before giving Railway access to
   that Git revision. Keep the `android-v1` branch and `v1.0.0` tag as-is.
2. Create a dedicated Railway project/environment with a single service named
   `b7`. Connect the existing B7 repository and choose `android-v2`. Set
   **Root Directory** to `/backend` and **Config File** to
   `/backend/railway.toml`. Use the Dockerfile's default start command. Attach
   the volume at `/data` before deployment. Add no other services or public
   TCP proxy to this environment. Do not put an additional proxy in front of
   the Railway domain. Keep the service at one replica.
3. Set the variables below in Railway. Start with `B7_PUBLIC_HOST=b7-bootstrap.invalid`,
   an empty enrollment list and the Groq key unset. If the UI can't store an
   empty value, omit the variable. The default memory directory is created on
   the mounted volume. The launcher drops privileges before serving traffic.

   | Variable | Initial value and purpose |
   | --- | --- |
   | `B7_PRODUCTION` | `1` (Docker default, required). Disables API docs and requires private routes to use the approved host and an enrolled credential. |
   | `B7_PUBLIC_HOST` | Start with `b7-bootstrap.invalid`. Then set the exact hostname of the Railway HTTPS URL, without scheme, path, or port. |
   | `B7_ALLOWED_DEVICE_OWNERS` | Empty denies all private requests. Once ready, use the comma-separated device fingerprints prepared by Android. The fingerprint never grants API access by itself. |
   | `B7_ALLOW_INSECURE_MEMORY_HTTP` | `0`, or omit. Setting this to anything else prevents production startup. |
   | `B7_MEMORY_DIAGNOSTICS` | `0`, or omit. The production gate refuses to start with development diagnostics enabled. |
   | `B7_MEMORY_DIR` | `/data/memory` by default. Change only to a verified directory already restored directly under `/data`. |
   | `GROQ_API_KEY` | Omit for demo mode. Set in Railway's secured service variables and seal it once verified. Never copy it into Android, source, build arguments or logs. |
   | `GROQ_MODEL` | Omit to use B7's existing configured default. |
   | `PORT` | Let Railway provide the listening port. |

4. Deploy and wait for the health check. Under **Settings → Networking →
   Public Networking**, generate the HTTPS domain. Set `B7_PUBLIC_HOST` to
   that hostname, then apply the variable change. Run the following from
   Windows with the actual domain substituted. No device or provider
   credentials are needed for these checks.

   ```powershell
   $b7Host = 'your-service.up.railway.app'
   curl.exe -i "https://$b7Host/health"
   curl.exe -i "https://$b7Host/settings"
   curl.exe -i "http://$b7Host/settings"
   ```

   Expect 200 with demo mode on `/health`, 401 over HTTPS on `/settings`,
   and an HTTPS redirect or rejection on HTTP. For private routes the app
   accepts Railway's edge-managed TLS headers only behind its isolated
   ingress boundary. If the HTTPS request returns 403, stop before copying
   private data. Verify the Railway domain, port, peer and header handling
   with sanitized metadata. Keep the production guard enabled.
5. Install the new B7 build over the existing Android installation using the
   same application ID and signing key. For an existing debug installation
   use the corresponding debug build signed with the same key. Do not
   uninstall or clear app data to switch signing keys. Open **Settings →
   Backend connection** and type the fresh HTTPS URL without saving yet.
   Choose **Prepare HTTPS enrollment** to start with fresh cloud memory.
   For migration choose **Use current memory identity** instead, while the
   current backend address is still the same LAN address. Review the
   destination and confirm. Copy only the displayed fingerprint into
   `B7_ALLOWED_DEVICE_OWNERS`. The app retains the device credential.
6. Complete the optional restore below, then apply the fingerprint and the
   selected `B7_MEMORY_DIR` in Railway. Save the HTTPS address in Android.
   In demo mode with Wi-Fi off, open Memory, switch levels and send one
   harmless explicit save such as `Remember that I enjoy paper marbling`.
   Verify the resulting L1 record and restart the Railway service. Reopen
   Memory and verify that the same record is still present. For an existing
   migration also check a known older record using the expected level.
   Android history is stored under the original backend address and remains
   there. The migration copies server memory and synchronized settings.
7. Only after the demo smoke test, add the Groq secret in Railway and
   redeploy. Verify a short multi-turn chat over cellular, plus recall from
   a fresh conversation. Check usage/latency and keep diagnostics to request
   IDs, status codes and configuration metadata. Record the working deploy
   ID and Git SHA for rollback.

References [Railway monorepo setup](https://docs.railway.com/deployments/monorepo),
[public networking](https://docs.railway.com/networking/public-networking),
and [edge networking](https://docs.railway.com/networking/edge-networking).

## Migrate existing SQLite memory

The app keys a private identity by backend address. A database copied from
the laptop can be opened by the same Android identity after the explicit
carry-over step. A fresh Android installation or newly generated identity
cannot access the old namespace just by knowing its fingerprint. Keep the
original APK signing key, installation and LAN URL until migration is
verified. Anyone who can administer the Railway project or read its
volume/backup files may have access to those memories. Treat the SQLite
files and any exports as private, restrict project membership, and keep
off-host copies encrypted. The SQLite files are readable within the service
and have no application-level encryption.

1. Close chat and stop the LAN Uvicorn process normally before copying so
   writes do not span the migration. Find the actual `B7_MEMORY_DIR` the
   process used. With the default, use the following in the Windows
   `backend` directory and choose a new archive in a private location.

   ```powershell
   $source = (Resolve-Path '.\.memory-data').Path
   $backup = Join-Path $env:USERPROFILE ('b7-lan-' + (Get-Date -Format yyyyMMdd-HHmmss) + '.b7-backup.zip')
   python -m app.memory_snapshot snapshot $source $backup
   ```

   The utility uses SQLite's backup API, validates each new database and
   keeps the existing owner names, records, levels, expiry, evidence and
   server-side settings. It skips the regenerated coordination database
   and separate JSON exports. Preserve existing exports separately if
   needed. A missing source or an empty/wrong memory root is an error.
2. With cloud enrollment still closed, use the official Railway CLI on
   your laptop. `railway link` must select the dedicated project,
   environment and `b7` service. Confirm the selected volume before upload.
   Use unique names for repeat attempts.

   ```powershell
   railway login
   railway link
   railway volume list
   railway volume files upload "$backup" /b7-lan-import.b7-backup.zip
   railway ssh
   ```

   In the Railway shell for that service run

   ```sh
   cd /srv/b7
   python -m app.memory_snapshot restore /data/b7-lan-import.b7-backup.zip /data/imported-lan-v1
   chown -R 10001:10001 /data/imported-lan-v1
   ```

   Check that the device count matches. Restore verifies integrity and
   refuses an existing target. Set `B7_MEMORY_DIR=/data/imported-lan-v1`
   and enroll the carried-over device as described above. Keep the original
   laptop data and off-host backup. Do not write to both backends during
   cutover. Unlisted owners remain unavailable in the cloud.

## Backups and rollback

- Enable scheduled volume backups in Railway and periodically verify a
  restore from an independent copy. Prefer a daily schedule initially and
  review usage/retention under the project's backup settings.
- For an off-host snapshot, deploy an empty enrollment list and wait for
  that deployment to become healthy so no private writes are in flight.
  From a Railway shell run `cd /srv/b7` and
  `python -m app.memory_snapshot snapshot /data/imported-lan-v1 /data/b7-cloud-01.b7-backup.zip`,
  substituting the active memory directory and a new archive name. In
  PowerShell, download with
  `railway volume files download /b7-cloud-01.b7-backup.zip "$env:USERPROFILE\b7-cloud-01.b7-backup.zip"`.
  Verify the download using `python -m app.memory_snapshot restore` to a
  new local directory in secure storage. Reinstate the enrolled
  fingerprints when the snapshot is finished. Avoid accumulating archive
  copies on the service volume. Keep independent off-host copies.
- To roll back code, choose a known-good **production-configured** deploy
  compatible with the same storage layout. Verify the mount, production
  variables and enrollments after rollback. Leave `B7_MEMORY_DIR` pointing
  at the existing data. If the issue is data-related, keep the current data
  and restore the backup into a new directory before selecting that
  directory in Railway. Railway's in-place volume restore can replace
  newer files, so use the new-directory procedure to preserve them.
- To return to LAN testing, pause cloud writes and keep a backup of any
  new cloud data first. Point the existing debug installation back at
  its original LAN URL and restart the original laptop backend as before.
  The datasets diverge after cutover. Reconcile or export new memories
  explicitly before discarding anything. A production release APK uses
  HTTPS even when pointed at the laptop.
