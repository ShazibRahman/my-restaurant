# My Restaurant — QR table ordering

Single-restaurant ordering app: customers scan the QR on their table, order from their phone (no signup), and staff manage the menu, photos, tables and orders from a private admin panel.

- **Backend:** `app/backend/` — SQLAlchemy ORM models, Pydantic DTOs, repositories, services, scheduler, job locks, config, security, media (no raw SQL data queries).
- **UI / web:** `app/web/` — FastAPI routers, Jinja2 templates, CSS.
- **Entry point:** `uvicorn main:app`.

## Run locally (development)

Copy `.env.example` to `.env`, fill in the values, then start the app. The app loads `.env` from the project root at startup; real environment variables override values from `.env`.

```bash
cp .env.example .env
# edit .env (set ADMIN_PASSWORD, PUBLIC_BASE_URL, S3 settings, etc.)
uv run uvicorn main:app --host 0.0.0.0 --port 8765
```

Required environment variables (see `.env.example` for all of them):

| Variable | Description |
|---|---|
| `DB_PATH` | SQLite database file, e.g. `data/restaurant.db` |
| `UPLOAD_DIR` | Local image upload folder, e.g. `data/uploads` |
| `LOG_DIR` | Log folder, e.g. `data/logs` |
| `ADMIN_USERNAME` | Admin login email (legacy simple username still accepted; e.g. `admin@example.com`) |
| `ADMIN_PASSWORD` | Admin password, minimum 8 characters (used to create the first admin) |
| `PUBLIC_BASE_URL` | Base URL for QR links, e.g. `https://restaurant.example.com` or `http://localhost:8765` |

Optional variables: `FORWARDED_ALLOW_IPS` (reverse proxy IP allowed to send `X-Forwarded-For`; set this to your proxy's IP), `ADMIN_PATH` (fixed admin URL path; empty = random), `ADMIN_RESET_PASSWORD` (set to `1` once to reset the admin password, then unset), `SECRET_KEY` (cookie signing key ≥ 32 chars; empty = auto-generated in `data/secret.key`), `EMAIL_BACKEND` (`disabled` default or `smtp`), `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, `SMTP_STARTTLS`, `SMTP_USE_SSL`, `EMAIL_CATEGORY_HEADER`, `EMAIL_CATEGORY`, `S3_BASE_URL`, `S3_BUCKET`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_REGION`, `S3_PUBLIC_BASE_URL`, `S3_PREFIX`, `LOG_LEVEL`, `LOG_RETENTION_DAYS`, `IMAGE_CLEANUP_ENABLED`, `IMAGE_CLEANUP_CRON`, `IMAGE_CLEANUP_GRACE_SECONDS`.

Environment parsing lives in one owning seam per feature under `app/backend/config/` (paths, secret, public URL, admin, bot blocker, S3, image cleanup, memcached) plus the scheduler, lock, email, and logging config modules. Startup resolves values once; `app/main.py` and services do not read environment variables directly.

## Production service (this server)

The app runs as a detached background process managed by `scripts/service.sh`, with environment variables loaded from `.env`:

```bash
./scripts/service.sh restart
./scripts/service.sh status
./scripts/service.sh stop
tail -f "data/logs/app-$(date +%F).log"
curl -sS -o /dev/null -w "%{http_code}\n" https://restaurant.example.com/
```

- `scripts/service.sh start` launches a small watchdog that restarts Uvicorn if it exits; PID is stored in `data/my-restaurant.pid`.
- `cron` `@reboot` starts `scripts/service.sh start` after a reboot.
- Restart the service after changing code or `.env`.

### Admin panel address

The admin panel lives at a **random, unguessable path** generated on first run (for example `/staff-kAF_lz4p_NBRsxow88waZRqc`), stored in the database and written to `data/admin_path.txt`. `/admin` itself returns 404, and customer pages never link to the admin panel.

- Read your panel path: `cat data/admin_path.txt`
- To choose a fixed path: `export ADMIN_PATH="/my-back-office-7x2k"` before starting.
- Open `http://<server>:8765<ADMIN_PATH>/login` to sign in. The first run creates the admin user from `ADMIN_USERNAME` / `ADMIN_PASSWORD`; the password is stored as an **Argon2id** hash.
- Security: failed logins lock that IP+username temporarily (5 failures → 5-minute lock), signed HttpOnly cookies carry a session version, and every request passes through an in-memory per-IP rate limiter (`429` with `Retry-After` when exceeded). Sign out and sign out all devices both revoke the server-side admin session version. Change the password in **Settings → Account security** (signs out other devices) or **Sign out all devices**.
- Forgot the password? Restart once with `ADMIN_RESET_PASSWORD=1` and a new `ADMIN_PASSWORD` env value to reset it. Unset `ADMIN_RESET_PASSWORD` afterwards.

### Admin email login & password reset

- Set `ADMIN_USERNAME` to the admin email address. Existing single-admin installs are renamed to that email at startup without losing the password, data, or active sessions.
- Forgot-password is disabled by default. Enable it with `EMAIL_BACKEND=smtp` plus the `SMTP_*` variables in `.env.example`; any standard SMTP provider works.
- Provider-specific email analytics/category headers can be configured generically with `EMAIL_CATEGORY_HEADER` and `EMAIL_CATEGORY`; leave both empty to omit the header.
- When email is disabled or `PUBLIC_BASE_URL` is missing/invalid, **Forgot password?** is hidden and all forgot/reset routes return 404.
- When enabled, the emailed reset link expires after 30 minutes and is single-use. Failed/mismatched reset attempts do not consume the link or sign out sessions; requesting a new link keeps still-valid earlier links until one reset succeeds.
- A successful reset updates the Argon2id hash, signs out all admin sessions, and revokes every reset token for that admin.
- Reset emails include an inline PNG brand logo (embedded in the email, not loaded from an external URL) with a plain-text fallback. Reset links use the trusted `PUBLIC_BASE_URL`.
- Reset requests have a **2-minute resend cooldown** per IP + email; the forgot-password page shows a live countdown and disables the button until it reaches 0. The cooldown is in-memory and resets on restart.
- `ADMIN_RESET_PASSWORD=1` remains an emergency fallback and should be unset afterwards.

### Ordering from a phone

Production QR links use `PUBLIC_BASE_URL=https://restaurant.example.com`.

For local Wi-Fi testing:

1. Keep the server bound to `0.0.0.0` (not `127.0.0.1`).
2. Find the computer's Wi-Fi IP, e.g. `hostname -I` → `192.168.0.191`.
3. Set `PUBLIC_BASE_URL=http://192.168.0.191:8765` in `.env` (or export it) and restart the app; QR links use that URL, falling back to the browser's request address when it is empty.
4. In **Tables**, add tables, then open **QR codes** and print the sheet.
5. On the phone (same Wi-Fi), scan the table QR — or open `http://192.168.0.191:8765/t/<table-token>` directly. The page opens that table's menu.

If a phone cannot connect, check that the firewall allows the port from the LAN and that the Wi-Fi access point is not blocking client-to-client traffic.

## Reports & earnings (admin → Reports)

Server-rendered analytics dashboard (no external chart libraries):
- **Selected day earnings** (served orders only, cancelled excluded — same day-attribution as POS daily sales reports), served order count, average ticket (AOV), and current open-orders value.
- **Month-to-date earnings** and served orders.
- **Best sellers**: top 5 by quantity sold (then revenue) for the selected day and for the month, with revenue share bars.
- **Last 14 days** earnings bar chart and **sales by hour** (24-hour bar chart, peak hours visible at a glance) for the selected day.
- **Calendar view**: month grid showing daily earnings + order count per day; click any day to inspect it, arrows move between months, date picker jumps to any day.
- Cancelled orders never count as earnings; `placed`/`preparing` orders show only in “Open right now”.

## Daily flow

- **Orderer (concurrency-safe):** the first phone to place an order at a table becomes that table's orderer; the claim is atomic inside SQLite `BEGIN IMMEDIATE`, so simultaneous first orders from multiple phones yield exactly one winner and 403 Forbidden for the rest. Friends at the same table can browse the menu, veg-only filter and watch orders, but can't place or change anything (they see a clear view-only notice). Close table vs place-order races are serialized too: either the order lands first (close refused until served) or close bumps the sitting first (old sitting order gets 403).
- **One-minute edit window:** the phone that placed an order can change quantities or delete items on that order for **one minute after placing** (while its status is Placed). After one minute — or as soon as staff start preparing — the order locks and the phone shows a simple notice to **get changes from the counter**. Non-orderer phones get the same counter message if they try to change anything. Food and drinks follow the same rule (no separate beverage feature).
- **Admin:** the Orders board refreshes in the background every 10 seconds without interrupting typing, and shows a **bell with unread badge + notification list**, pop-up toasts (order #, table, total), a tab-title counter and a chime when a new order arrives. Use Start preparing → Mark served / Cancel, or Edit items (change quantities, Delete buttons per line, add-item form). Admin can edit prices, photos, availability and move items between categories in Menu.
- **Price rule:** menu price edits never rewrite an order already placed — order lines keep their original snapshot price.
- **Receipts (PDF for thermal/receipt printers):** 80 mm-wide PDF receipts with the bundled free Roboto font (Apache 2.0, supports ₹). Customers download a PDF receipt per order and a **merged table receipt PDF** combining every non-cancelled order of the current sitting. Staff open **Print receipt / Print table receipt** from the Orders/Tables pages — the PDF opens inline so you can print it to your local receipt printer (works even after orders are served; past-sitting orders stay individually printable by staff). PDFs show items, quantities, prices and totals only — no workflow status labels.
- **Between groups:** mark orders served/cancelled, collect payment offline, then **Close table**. The same printed QR works for the next group; old phones are locked out. **Automatic table open:** if all orders in the current sitting are served (or cancelled) and the latest one was updated **at least 1 hour ago**, the table automatically marks itself **Open** as a fresh sitting — old phones get the ended-sitting message and the same QR starts clean for the next group, no staff action needed (checked lazily on QR scans/customer requests and every admin board poll). **Reset orderer** is only for the same group (e.g. orderer's phone died). **Rotate QR** invalidates a leaked printed QR.

## Money, photos & app settings

- Default currency is **INR (₹)**; change code/symbol in **Admin → Settings**.
- Dish photos accept JPG, PNG, GIF or WebP up to 5 MB. When S3 storage is configured, the server validates the image bytes, center-crops it to two small JPEG sizes — **480×480** for customer menu cards and **160×160** for admin thumbnails — and uploads both to the bucket with a random filename. Metadata and EXIF are stripped during processing. Each upload is decoded once and processed through a **2-slot queue** (extra uploads wait). Without S3 variables, photos fall back to `data/uploads/` with generated filenames.

### S3 photo storage

Set these environment variables (all required to enable S3 uploads):

```bash
export S3_BASE_URL="https://s3.example.com"
export S3_BUCKET="menu-images"
export S3_ACCESS_KEY="your-access-key"
export S3_SECRET_KEY="your-secret-key"
# optional:
export S3_REGION="us-east-1"
export S3_PUBLIC_BASE_URL="https://s3.example.com/menu-images"
export S3_PREFIX="local"   # optional folder prefix inside the bucket
```

Public image URLs are `<S3_PUBLIC_BASE_URL or S3_BASE_URL/S3_BUCKET>[/<S3_PREFIX>]/<random-filename>`; admin thumbnails use the same name with `-thumb` before the extension. The bucket (and prefix, if configured) should allow public read. `S3_PREFIX` isolates uploads and orphan cleanup to that key prefix, so a local/test setup can share the existing bucket without touching other files. Existing local files in `data/uploads/` keep working when copied to the bucket with the same filenames and matching `-thumb.<same-extension>` variants (re-uploading through the admin UI generates JPEG variants automatically).

## Logging

App and Uvicorn access/error logs are written to **daily files** in `data/logs/`:

```text
data/logs/app-2026-12-29.log
data/logs/app-2026-12-28.log
...
```

Logs rotate at midnight and files older than **15 days** are deleted automatically. Useful events include startup config, login success/failure/lockout, order placement/status changes, rate-limit blocks, and cross-site request blocks. Normal app/Uvicorn logs are written to these files only — not systemd journal or `/var/log/syslog`. Early startup failures before logging is configured go to `data/logs/startup.log`.

```bash
tail -f "data/logs/app-$(date +%F).log"
```

Logging environment values (loaded from `.env`): `LOG_DIR` (required), `LOG_LEVEL` (default `INFO`), `LOG_RETENTION_DAYS` (default `15`).

### Scheduled image cleanup

An in-process scheduler (`@scheduled` jobs in `app/backend/scheduler.py`) runs a cron-style job to reconcile storage against the database and delete image files (card + `-thumb`) not referenced by any menu item. The scheduler acquires the configured job lock around each run. `IMAGE_CLEANUP_CRON` is required when cleanup is enabled; startup fails if it is missing or blank. Example daily at 03:00:

```env
IMAGE_CLEANUP_ENABLED=true
IMAGE_CLEANUP_CRON="0 3 * * *"
IMAGE_CLEANUP_GRACE_SECONDS=3600
```

`IMAGE_CLEANUP_CRON` uses strict 5-field cron syntax (minute hour day month weekday). Works with both S3 and local `data/uploads/`; only managed image filenames are touched. `IMAGE_CLEANUP_GRACE_SECONDS` is resolved once at startup and stored on `app.state`; files uploaded within that grace period are skipped to avoid racing with an upload whose DB save is still in progress. An invalid cron expression logs an error and disables cleanup instead of stopping the app.

### Job locks

Scheduled jobs run through the scheduler, which acquires and releases a job lock keyed by job name. `JOB_LOCK_BACKEND=file` (default) uses a local `fcntl` lock in `JOB_LOCK_DIR` (or next to the database). `JOB_LOCK_BACKEND=memcached` shares the lock across servers using `pymemcache`; then `MEMCACHED_HOST`, `MEMCACHED_PORT`, `JOB_LOCK_TTL_SECONDS`, and `MEMCACHED_PREFIX` are required and startup fails if any is missing or blank. The memcached client is a lazy process-wide singleton. Lock failures are logged and the job is skipped.

## Data & backups

Runtime data lives in `data/` (gitignored): `restaurant.db`, `secret.key`, `uploads/`, `admin_path.txt`, `logs/`. Back up the required files together; losing `secret.key` signs everyone out.

## Deployment (workers)

The service wrapper runs **one** uvicorn worker:

```bash
.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8765 --workers 1 \
  --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-10.10.10.1}"
```

- One worker already handles concurrent requests through FastAPI's threadpool, and SQLite serializes writes anyway.
- SQLite business transactions (`BEGIN IMMEDIATE`), single-admin-session (`session_version`), secret key and admin path are safe across multiple worker processes (settings are read fresh from the DB, no stale in-process cache).
- **Known multi-worker caveat:** the per-IP request limiter and failed-login throttle are in-memory, so with `--workers N` each worker keeps its own counters (effective limits × N and login lockouts per worker). For shared limits across workers you would need Redis/DB-backed limiters. Keep `--workers 1`.

## Accepted operational risks

- **Single admin:** notification read state is shared for the one admin account; do not reuse the app with multiple independent admin accounts.
- **Leaked QR access:** anyone holding a printed table QR can view that table's current sitting orders/bill until staff **Close table** or **Rotate QR** (emergency only). Staff can reset the orderer to stop a leaked phone ordering.
- **Order caps:** an orderer can place orders up to 50 lines × qty 20 × price cap ₹100,000 and 60 writes/minute/IP. Staff can cancel orders or close the table; no automatic per-table cap is implemented.
- **Login throttle:** keyed by IP+username in memory (capped/pruned). A distributed brute force across many IPs bypasses the per-IP lock; the admin password must remain strong and `ADMIN_RESET_PASSWORD` must be unset after use. Memory is cleared on restart.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## License

Apache License 2.0 — see [LICENSE](LICENSE). You are free to use, modify, and distribute this project under its terms.
