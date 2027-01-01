#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PID_FILE="$ROOT/data/my-restaurant.pid"
LOG_DIR="$ROOT/data/logs"
STARTUP_LOG="$LOG_DIR/startup.log"
resolve_proxy_ips() {
  local env_file="${1:-$ROOT/.env}" from_file=""
  if [ -z "${FORWARDED_ALLOW_IPS+x}" ] && [ -f "$env_file" ]; then
    from_file="$("$ROOT/.venv/bin/python" - "$env_file" <<'PY'
import sys
from dotenv import dotenv_values
value = dotenv_values(sys.argv[1]).get("FORWARDED_ALLOW_IPS")
print("" if value is None else str(value).strip())
PY
)" || from_file=""
    if [ -n "$from_file" ]; then
      FORWARDED_ALLOW_IPS="$from_file"
    fi
  fi
  printf '%s' "${FORWARDED_ALLOW_IPS:-${from_file:-127.0.0.1}}"
}

resolve_env_value() {
  local name="$1" env_file="${2:-$ROOT/.env}" from_file=""
  if [ -n "${!name+x}" ]; then
    printf '%s' "${!name}"
    return 0
  fi
  if [ -f "$env_file" ]; then
    from_file="$("$ROOT/.venv/bin/python" - "$env_file" "$name" <<'PY'
import sys
from dotenv import dotenv_values
value = dotenv_values(sys.argv[1]).get(sys.argv[2])
print("" if value is None else str(value).strip())
PY
)" || from_file=""
  fi
  printf '%s' "$from_file"
}

trim_spaces() {
  local value="$1"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  printf '%s' "$value"
}

resolve_workers() {
  local env_file="${1:-$ROOT/.env}" raw backend
  raw="$(trim_spaces "$(resolve_env_value UVICORN_WORKERS "$env_file")")"
  raw="${raw:-1}"
  if [[ ! "$raw" =~ ^[1-9][0-9]*$ ]]; then
    echo "Invalid UVICORN_WORKERS: must be a positive integer." >&2
    return 1
  fi
  backend="$(trim_spaces "$(resolve_env_value RATE_LIMIT_BACKEND "$env_file")")"
  backend="$(printf '%s' "$backend" | tr '[:upper:]' '[:lower:]')"
  backend="${backend:-memory}"
  if (( raw > 1 )) && [[ "$backend" != "redis" ]]; then
    echo "UVICORN_WORKERS > 1 requires RATE_LIMIT_BACKEND=redis." >&2
    return 1
  fi
  printf '%s' "$raw"
}

resolve_proxy_ips >/dev/null
PROXY_IPS="${FORWARDED_ALLOW_IPS:-127.0.0.1}"

is_our_process() {
  local pid="${1:-}"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  [[ -r "/proc/$pid/cmdline" ]] || return 1
  local -a argv=()
  mapfile -d '' -t argv < "/proc/$pid/cmdline" 2>/dev/null || return 1
  [[ ${#argv[@]} -ge 2 ]] || return 1
  case "${argv[0]}" in
    "$ROOT/.venv/bin/python"|"$ROOT/.venv/bin/python3"|"$ROOT/.venv/bin/python3.15"|"$ROOT/.venv/bin/uvicorn") ;;
    *) return 1 ;;
  esac
  local i found_uv=0 found_main=0 port_ok=0 host_ok=0
  for ((i = 0; i < ${#argv[@]}; i++)); do
    [[ "${argv[$i]}" == *"uvicorn" ]] && found_uv=1
    [[ "${argv[$i]}" == "main:app" ]] && found_main=1
    if [[ "${argv[$i]}" == "--port" && "${argv[$((i + 1))]:-}" == "8765" ]]; then
      port_ok=1
    fi
    if [[ "${argv[$i]}" == "--host" && "${argv[$((i + 1))]:-}" == "0.0.0.0" ]]; then
      host_ok=1
    fi
  done
  ((found_uv && found_main && port_ok && host_ok))
}

is_watchdog_process() {
  local pid="${1:-}"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  [[ -r "/proc/$pid/cmdline" ]] || return 1
  local -a argv=()
  mapfile -d '' -t argv < "/proc/$pid/cmdline" 2>/dev/null || return 1
  [[ ${#argv[@]} -ge 8 ]] || return 1
  [[ "${argv[0]##*/}" == "bash" && "${argv[1]}" == "-c" &&
     "${argv[2]}" == *'root="$1"; log="$2"; shift 2'* &&
     "${argv[3]}" == "_" && "${argv[4]}" == "$ROOT" &&
     "${argv[5]}" == "$STARTUP_LOG" &&
     "${argv[6]}" == "$ROOT/.venv/bin/uvicorn" &&
     "${argv[7]}" == "main:app" ]]
}

rotate_startup_log() {
  local log="${1:?}" max_bytes="${2:-5242880}"
  if [ -f "$log" ] && [ "$(stat -c%s "$log" 2>/dev/null || echo 0)" -ge "$max_bytes" ]; then
    mv -f "$log" "$log.1"
    chmod 600 "$log.1" 2>/dev/null || true
  fi
  (umask 077; : >> "$log")
  chmod 600 "$log" 2>/dev/null || true
}

find_service_pid() {
  local pid proc file_pid=""
  if [ -f "$PID_FILE" ]; then
    file_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if is_watchdog_process "$file_pid"; then
      printf '%s\n' "$file_pid"
      return 0
    fi
  fi
  # Fallback: recover even if the PID file was lost or edited to a wrong PID.
  # Prefer the watchdog/session leader over a child uvicorn process.
  for proc in /proc/[0-9]*; do
    pid="${proc##*/}"
    if is_watchdog_process "$pid"; then
      printf '%s\n' "$pid"
      return 0
    fi
  done
  if is_our_process "$file_pid"; then
    printf '%s\n' "$file_pid"
    return 0
  fi
  for proc in /proc/[0-9]*; do
    pid="${proc##*/}"
    if is_our_process "$pid"; then
      printf '%s\n' "$pid"
      return 0
    fi
  done
  return 1
}

running_pid() {
  local pid
  pid="$(find_service_pid)" || return 1
  if [ ! -f "$PID_FILE" ] || [ "$(cat "$PID_FILE" 2>/dev/null || true)" != "$pid" ]; then
    mkdir -p "$(dirname "$PID_FILE")"
    printf '%s\n' "$pid" > "$PID_FILE" 2>/dev/null || true
  fi
  printf '%s\n' "$pid"
}

start() {
  local pid
  if pid="$(running_pid)"; then
    echo "my-restaurant already running (pid $pid)"
    return 0
  fi
  if [ -f "$ROOT/pyproject.toml" ] && [ -f "$ROOT/uv.lock" ]; then
    if ! command -v uv >/dev/null 2>&1; then
      echo "uv is required on PATH to start the service (uv sync --frozen)." >&2
      return 1
    fi
    if ! (cd "$ROOT" && uv sync --frozen); then
      echo "dependency sync failed: uv sync --frozen" >&2
      return 1
    fi
    resolve_proxy_ips >/dev/null
    PROXY_IPS="${FORWARDED_ALLOW_IPS:-127.0.0.1}"
  fi
  local workers
  workers="$(resolve_workers)" || return 1
  local -a CMD=(
    "$ROOT/.venv/bin/uvicorn" main:app
    --host 0.0.0.0 --port 8765 --workers "$workers"
    --no-access-log --no-server-header
    --proxy-headers --forwarded-allow-ips="$PROXY_IPS"
  )
  mkdir -p "$LOG_DIR"
  rotate_startup_log "$STARTUP_LOG"
  printf '%s forwarded_allow_ips=%s\n' "$(date "+%Y-%m-%d %H:%M:%S")" "$PROXY_IPS" >> "$STARTUP_LOG"
  if [ -z "${FORWARDED_ALLOW_IPS:-}" ]; then
    printf '%s warning: FORWARDED_ALLOW_IPS is unset; using %s. Set it to your reverse proxy IP.\n' \
      "$(date "+%Y-%m-%d %H:%M:%S")" "$PROXY_IPS" >> "$STARTUP_LOG"
  fi
  export -f rotate_startup_log
  rm -f "$PID_FILE"
  setsid bash -c '
    root="$1"; log="$2"; shift 2
    cd "$root"
    while true; do
      rotate_startup_log "$log"
      "$@" >> "$log" 2>&1
      code=$?
      printf "%s uvicorn exited with status %s; restarting in 3s\n" "$(date "+%Y-%m-%d %H:%M:%S")" "$code" >> "$log"
      sleep 3
    done
  ' _ "$ROOT" "$STARTUP_LOG" "${CMD[@]}" </dev/null >/dev/null 2>&1 &
  pid=$!
  echo "$pid" > "$PID_FILE"
  sleep 0.5
  if ! is_watchdog_process "$pid"; then
    rm -f "$PID_FILE"
    echo "my-restaurant failed to start (see $STARTUP_LOG)" >&2
    return 1
  fi
  echo "my-restaurant started (pid $pid)"
}

stop() {
  local pid remaining
  if ! pid="$(running_pid)"; then
    rm -f "$PID_FILE"
    echo "my-restaurant is not running"
    return 0
  fi
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 30); do
    remaining="$(find_service_pid || true)"
    [ -z "$remaining" ] && break
    sleep 0.2
  done
  for _ in $(seq 1 10); do
    remaining="$(find_service_pid || true)"
    [ -z "$remaining" ] && break
    kill -KILL -- "-$remaining" 2>/dev/null || kill -KILL "$remaining" 2>/dev/null || true
    sleep 0.2
  done
  rm -f "$PID_FILE"
  echo "my-restaurant stopped"
}

status() {
  local pid
  if pid="$(running_pid)"; then
    echo "my-restaurant running (pid $pid)"
  else
    echo "my-restaurant stopped"
    return 1
  fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case "${1:-}" in
    start) start ;;
    stop) stop ;;
    restart) stop; start ;;
    status) status ;;
    *) echo "usage: $0 {start|stop|restart|status}" >&2; exit 2 ;;
  esac
fi
