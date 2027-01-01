# My Restaurant — QR table ordering

Single-restaurant ordering app: customers scan the QR on their table, order from their phone (no signup), and staff manage the menu, photos, tables and orders from a private admin panel. FastAPI + SQLAlchemy + SQLite + Jinja2 + vanilla CSS/JS; entry point is `uvicorn main:app`.

## Run locally

Copy `.env.example` to `.env`, fill in the values, then start the app. Real environment variables override `.env`.

```bash
cp .env.example .env
# edit .env (ADMIN_PASSWORD, PUBLIC_BASE_URL, etc.)
uv run uvicorn main:app --host 0.0.0.0 --port 8765 --no-access-log
```

Required environment variables (see `.env.example` for all options):

| Variable | Description |
|---|---|
| `DB_PATH` | SQLite database file, e.g. `data/restaurant.db` |
| `UPLOAD_DIR` | Local image upload folder, e.g. `data/uploads` |
| `LOG_DIR` | Log folder, e.g. `data/logs` |
| `ADMIN_USERNAME` | Admin login email |
| `ADMIN_PASSWORD` | Admin password, minimum 8 chars (creates first admin) |
| `PUBLIC_BASE_URL` | Public base URL for QR/reset links |

Optional settings include `FORWARDED_ALLOW_IPS`, `ADMIN_PATH`, `ADMIN_RESET_PASSWORD`, `SECRET_KEY`, `EMAIL_BACKEND`/`SMTP_*`, `S3_*`, `LOG_*`, `RATE_LIMIT_*`, `RATE_LIMIT_BACKEND`/`RATE_LIMIT_REDIS_PREFIX`, `RESTAURANT_TIMEZONE`, `IMAGE_CLEANUP_*`, `JOB_LOCK_*`, `REDIS_URL`, and `UVICORN_WORKERS`.

## Admin access and password recovery

- The admin path is random/unguessable on first run, stored in the database and `data/admin_path.txt`; set `ADMIN_PATH` to pin a path.
- Sign in at `http://<server>:8765<ADMIN_PATH>/login`. First run creates the Super Admin from `ADMIN_USERNAME`/`ADMIN_PASSWORD` (Argon2id hash). The Super Admin manages roles and staff; new staff start disabled until enabled and password setup completes.
- **Forgot password** is available only when SMTP email and a valid `PUBLIC_BASE_URL` are configured. It is Super Admin recovery only; staff resets are sent by the Super Admin from Users.
- Emergency reset: restart once with `ADMIN_RESET_PASSWORD=1` and a new `ADMIN_PASSWORD`, then unset `ADMIN_RESET_PASSWORD`.
- Security basics: signed HttpOnly session cookies; failed logins, customer sessions, staff users and invalid QR attempts are rate-limited in memory or shared Redis; dynamic responses are `no-store`.

## Production service

The service wrapper runs detached Uvicorn workers with `.env` loaded, runs `uv sync --frozen` before starting, and disables the Uvicorn `Server` response header; `uv` must be on `PATH`. `UVICORN_WORKERS` defaults to `1`; values above `1` are refused unless `RATE_LIMIT_BACKEND=redis`. Restart after changing code or `.env`.

```bash
./scripts/service.sh restart   # or start | status | stop
tail -f "data/logs/app-$(date +%F).log"
```

PID lives in `data/my-restaurant.pid`; `scripts/service.sh` spawns a watchdog. For reverse proxies, set `FORWARDED_ALLOW_IPS` to the proxy IP and use HTTPS with `PUBLIC_BASE_URL`; the proxy must forward `X-Forwarded-Proto: https`. Keep one Uvicorn worker with `RATE_LIMIT_BACKEND=memory`: rate limiters, login throttles, cooldowns and bot blocking are per worker. With `RATE_LIMIT_BACKEND=redis` all of that state is shared and multiple workers are allowed; `JOB_LOCK_BACKEND=redis` alone does not make memory rate limiting multi-worker safe. Standalone Redis only; use localhost, `noeviction`, a bounded `maxmemory` (e.g. `64mb`), and no persistence is recommended for these short-lived keys (Redis restart clears counters/locks; jobs remain idempotent). Direct `uvicorn` invocation bypasses the wrapper's worker guard; keep one worker unless rate limiting uses Redis.

## Daily flow

- **Orderer:** the first phone to place an order at a table becomes its orderer; other phones can browse and view but cannot order or change items. The orderer can edit/delete items for **one minute** while the order is Placed; after that, staff changes handle it.
- **Orders board:** refreshes every 10 seconds with unread notifications, toasts, sound and title count. Staff mark preparing/served/cancelled, edit items, and print PDF receipts (`Print receipt` / merged `Print table receipt`; 80 mm thermal, no status labels). Menu price edits never rewrite placed orders.
- **Tables:** **Close table** starts a fresh sitting on the same QR once open orders are cleared. If all orders are served/cancelled and untouched for 1 hour, the table auto-opens. **Reset orderer** lets another phone take over for the same group and appears only while an orderer is locked. **Rotate QR** invalidates the old printed QR and existing customer cookies.
- **Reports:** selected day/MTD earnings, served order count, average ticket, best sellers, 14-day and hourly charts, and clickable calendar; cancelled orders never count as earnings.
- **Phone setup:** set `PUBLIC_BASE_URL` to the server's LAN IP/domain, add tables in **Tables**, print the QR sheet from **QR codes**, then scan/open `http://<server>:8765/t/<table-token>` on the phone.

## Photos and S3 storage

Dish photos accept JPG, PNG, GIF or WebP up to 5 MB. With S3 configured, uploads are validated, EXIF-stripped and stored as 480×480 and 160×160 JPEG variants; without S3, files stay in `data/uploads/`.

```bash
export S3_BASE_URL="https://s3.example.com"
export S3_BUCKET="menu-images"
export S3_ACCESS_KEY="..."
export S3_SECRET_KEY="..."
# optional: S3_REGION, S3_PUBLIC_BASE_URL, S3_PREFIX
```

The bucket/prefix needs public read access. `S3_PREFIX` isolates uploads and cleanup from other files in the bucket.

## Data, backups and logs

Runtime data lives in `data/` (gitignored): `restaurant.db`, `secret.key`, `uploads/`, `admin_path.txt`, `logs/`. Back up `secret.key` and `uploads/` with the database; losing `secret.key` signs everyone out. Do not copy only `restaurant.db` while running (WAL mode); use:

```bash
sqlite3 data/restaurant.db ".backup 'data/backup.sqlite3'"
```

Logs rotate daily in `data/logs/` (`LOG_RETENTION_DAYS`, default 15). Uvicorn access logs are disabled (`--no-access-log`); application and `uvicorn.error` logs go to the daily file. Optional scheduled image cleanup uses `IMAGE_CLEANUP_ENABLED=true` with strict 5-field `IMAGE_CLEANUP_CRON` evaluated in `RESTAURANT_TIMEZONE`; `JOB_LOCK_BACKEND=file` is default, or `redis` with `REDIS_URL`/`JOB_LOCK_REDIS_PREFIX` for a shared lock. `RATE_LIMIT_BACKEND=redis` uses `REDIS_URL`/`RATE_LIMIT_REDIS_PREFIX`; both backend selectors are independent. The old `JOB_LOCK_BACKEND=memcached` fails startup with a migration message.

## Operational notes

- Anyone holding a printed table QR can view that table's current sitting until **Close table** or **Rotate QR**; reset orderer only frees the ordering slot.
- Notification read state is per staff account: each staff keeps their own unread badge/read marker; opening the bell marks read only for that staff. One admin account per browser session; signing in as another account is rejected until sign-out.
- Customer order caps: 50 lines × qty 20, item price cap ₹100,000, plus write/placement rate limits. Keep `ADMIN_PASSWORD` strong and unset `ADMIN_RESET_PASSWORD` after use.
- Bot-block ops (Redis rate backend): `.venv/bin/python scripts/unblock_bot.py <ip>` unblocks one IP; `--all` deletes only the `v1:bot:*` namespace. It never clears login/rate/cooldown keys. With `RATE_LIMIT_BACKEND=memory`, restart the service to clear in-memory bans.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Redis tests require `redis-server` or `valkey-server` on `PATH`; the test helper starts temporary local instances on free ports (no Docker, no system Redis changes).

## License

Apache License 2.0 — see [LICENSE](LICENSE). You are free to use, modify, and distribute this project under its terms.
