#!/usr/bin/env python3
"""Safely unblock bot-blocked client IPs for the Redis rate-limit backend.

Usage (run from the project root):
    .venv/bin/python scripts/unblock_bot.py 203.0.113.7
    .venv/bin/python scripts/unblock_bot.py 2001:db8::1
    .venv/bin/python scripts/unblock_bot.py --all
    .venv/bin/python scripts/unblock_bot.py --help

Arguments:
    IP      One client IP to unblock (IPv4 or IPv6). IPv4/IPv6 canonical variants
            and IPv4-mapped IPv6 (`::ffff:a.b.c.d`) are tried. Use the exact IP
            string from the `bot_blocked` log if nothing matches; it must be the
            client IP the app sees after trusted proxy handling, not proxy IP.
    --all   Unblock every bot-blocked IP in this rate-limit namespace. Uses
            Redis SCAN on `<RATE_LIMIT_REDIS_PREFIX>v1:bot:*` with literal
            prefix filtering; never KEYS or FLUSHDB/FLUSHALL.

What it deletes:
    Only the hashed bot-block key `<prefix>v1:bot:<hmac-tag>` (one IP or all
    bot keys under the configured prefix). Login throttle, fixed-window rate
    counters, password-reset/account-email cooldowns, and job locks are not
    touched.

Configuration read from the project environment/.env:
    RATE_LIMIT_BACKEND=redis (required for this script)
    RATE_LIMIT_REDIS_PREFIX, REDIS_URL, SECRET_KEY or data/secret.key, DB_PATH
    The same SECRET_KEY/prefix must be used by every app worker/instance.

Memory backend:
    RATE_LIMIT_BACKEND=memory has no Redis bot keys and is not modified; the
    script prints restart guidance because restart clears in-memory bans.

Exit codes:
    0  success (or no matching key was present)
    1  Redis error
    2  invalid arguments/configuration or memory backend selected
"""

import argparse
import ipaddress
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from redis.exceptions import RedisError

from app.backend.config import load_env_file
from app.backend.config.paths import resolve_db_path
from app.backend.config.rate_limit_backend import RateLimitBackendConfig
from app.backend.config.redis import RedisConfig
from app.backend.config.redis_client import RedisClient
from app.backend.config.secret import resolve_secret_key
from app.backend.security.redis_key_hasher import RedisKeyHasher

MEMORY_GUIDANCE = (
    "RATE_LIMIT_BACKEND=memory: bot blocks live in process memory; restart the service "
    "to clear all bans (./scripts/service.sh restart). No Redis rate/login/cooldown state was changed."
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Delete bot-block keys under the configured Redis rate-limit prefix (v1:bot only).",
        epilog=(
            "Examples:\n"
            "  .venv/bin/python scripts/unblock_bot.py 203.0.113.7\n"
            "  .venv/bin/python scripts/unblock_bot.py --all\n"
            "Memory backend: restart the service to clear in-memory bans."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "ip",
        nargs="?",
        help="Specific client IP to unblock (IPv4 or IPv6 as seen by the app).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Unblock every bot-blocked IP under the configured rate-limit prefix.",
    )
    return parser


def _client():
    redis_config = RedisConfig.from_env()
    return RedisClient.get(redis_config.url)


def _glob_escape(value: str) -> str:
    return "".join("\\" + char if char in "\\*?[]" else char for char in value)


def _identity_variants(value: str, parsed) -> set[str]:
    identities = {value, str(parsed)}
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        mapped = str(parsed.ipv4_mapped)
        identities.update({mapped, f"::ffff:{mapped}"})
    elif isinstance(parsed, ipaddress.IPv4Address):
        identities.add(f"::ffff:{parsed}")
    return identities


def main(argv=None) -> int:
    load_env_file()
    parser = _parser()
    args = parser.parse_args(argv)
    if bool(args.ip) == bool(args.all):
        parser.error("provide either one IP address or --all")

    try:
        backend = RateLimitBackendConfig.from_env()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if backend.backend != "redis":
        print(MEMORY_GUIDANCE, file=sys.stderr)
        return 2

    try:
        secret = resolve_secret_key(None, resolve_db_path())
        hasher = RedisKeyHasher(backend.redis_prefix, secret)
        client = _client()
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        if args.all:
            bot_prefix = f"{hasher.prefix}v1:bot:"
            pattern = f"{_glob_escape(bot_prefix)}*"
            keys = sorted({
                key
                for key in client.scan_iter(match=pattern, count=500)
                if key.startswith(bot_prefix)
            })
            deleted = 0
            for index in range(0, len(keys), 100):
                deleted += int(client.delete(*keys[index:index + 100]) or 0)
            print(f"deleted {deleted} bot-block key(s) under {bot_prefix}")
            return 0

        value = args.ip.strip()
        try:
            parsed = ipaddress.ip_address(value)
        except ValueError:
            print(f"error: invalid IP address: {value!r}", file=sys.stderr)
            return 2
        identities = _identity_variants(value, parsed)
        keys = {hasher.key("v1:bot", identity) for identity in identities}
        deleted = sum(int(client.delete(key)) for key in keys)
        print(f"unblocked {value} (deleted_keys={deleted})")
        return 0
    except RedisError as exc:
        print(f"error: Redis unavailable ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        RedisClient.reset()


if __name__ == "__main__":
    raise SystemExit(main())
