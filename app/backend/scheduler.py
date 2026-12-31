"""In-process scheduled jobs: cron, fixed rate, and fixed delay."""

import logging
import math
import os
import threading
import time
from datetime import datetime

from croniter import croniter

logger = logging.getLogger("restaurant.scheduler")
_DISABLED = {"0", "false", "no", "off"}


def parse_cron(expression: str) -> str:
    if not isinstance(expression, str):
        raise ValueError("Cron expression must be a valid 5-field cron expression.")
    value = expression.strip()
    if len(value.split()) != 5 or not croniter.is_valid(value):
        raise ValueError("Cron expression must be a valid 5-field cron expression.")
    return value


def seconds_until_cron(expression: str, now: datetime | None = None) -> float:
    now = now or datetime.now()
    target = croniter(parse_cron(expression), now).get_next(datetime)
    return max(0.0, (target - now).total_seconds())


def _positive_seconds(name: str, value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive number of seconds.")
    return float(value)


def _non_negative_seconds(name: str, value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be zero or a positive number of seconds.")
    return float(value)


def scheduled(*, cron=None, fixed_rate=None, fixed_delay=None, initial_delay=0.0,
              enabled=True, name=None, pass_app=True, cron_env=None, enabled_env=None):
    has_cron = cron is not None or cron_env is not None
    modes = sum((has_cron, fixed_rate is not None, fixed_delay is not None))
    if modes != 1:
        raise ValueError("Use exactly one of cron, fixed_rate, or fixed_delay.")
    if cron is not None:
        cron = parse_cron(cron)
    if cron is not None and cron_env is not None:
        raise ValueError("Use either cron or cron_env, not both.")
    if cron_env is not None:
        if not isinstance(cron_env, str) or not cron_env.strip():
            raise ValueError("cron_env must be a non-empty environment variable name.")
        cron_env = cron_env.strip()
    if enabled_env is not None:
        if not isinstance(enabled_env, str) or not enabled_env.strip():
            raise ValueError("enabled_env must be a non-empty environment variable name.")
        enabled_env = enabled_env.strip()
    if fixed_rate is not None:
        fixed_rate = _positive_seconds("fixed_rate", fixed_rate)
    if fixed_delay is not None:
        fixed_delay = _positive_seconds("fixed_delay", fixed_delay)
    initial_delay = _non_negative_seconds("initial_delay", initial_delay)

    def decorator(fn):
        fn._scheduled_job = {
            "name": name or fn.__name__,
            "cron": cron,
            "cron_env": cron_env,
            "fixed_rate": fixed_rate,
            "fixed_delay": fixed_delay,
            "initial_delay": initial_delay,
            "enabled": bool(enabled),
            "enabled_env": enabled_env,
            "pass_app": bool(pass_app),
        }
        return fn

    return decorator


class Scheduler:
    def __init__(self, app, *, jobs=(), lock=None, clock=time.monotonic, now=None, tz=None):
        self.app = app
        self._job_lock = lock
        self._clock = clock
        self.tz = tz
        self._now = now if now is not None else (
            (lambda: datetime.now(tz)) if tz is not None else datetime.now
        )
        self._specs = []
        for job in jobs:
            meta = getattr(job, "_scheduled_job", None)
            if meta is None:
                raise ValueError(f"{job!r} is not decorated with @scheduled")
            self._specs.append({**meta, "fn": job})
        self._threads = []
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._started = False

    @property
    def threads(self):
        with self._lock:
            return list(self._threads)

    def _current_now(self) -> datetime:
        current = self._now()
        if self.tz is not None and current.tzinfo is None:
            return current.replace(tzinfo=self.tz)
        return current

    def start(self):
        with self._lock:
            if self._started:
                return self
            prepared = []
            for spec in self._specs:
                plan = self._plan(spec)
                if plan is not None:
                    prepared.append((spec, plan))
            self._started = True
            self._stop.clear()
            self._threads = []
            for spec, plan in prepared:
                thread = threading.Thread(
                    target=self._run, args=(spec, plan),
                    name=f"scheduler-{spec['name']}", daemon=True,
                )
                self._threads.append(thread)
                thread.start()
            logger.info("scheduler_started jobs=%s", len(self._threads))
        return self

    def stop(self):
        with self._lock:
            if not self._started:
                self._threads = []
                return
            self._started = False
            self._stop.set()
            threads = self._threads
            self._threads = []
        for thread in threads:
            thread.join(timeout=2)
        logger.info("scheduler_stopped jobs=%s", len(threads))

    def _plan(self, spec):
        name = spec["name"]
        env_name = spec["enabled_env"]
        if env_name:
            raw = os.environ.get(env_name, "").strip().lower()
            if raw in _DISABLED or (not raw and not spec["enabled"]):
                logger.info("scheduled_job_disabled name=%s reason=%s", name, env_name)
                return None
        elif not spec["enabled"]:
            logger.info("scheduled_job_disabled name=%s reason=disabled", name)
            return None
        if spec["cron_env"] is not None:
            raw = os.environ.get(spec["cron_env"], "")
            if not raw.strip():
                raise ValueError(
                    f"{spec['cron_env']} is required for scheduled job {name}."
                )
            expression = raw
        elif spec["cron"] is not None:
            expression = spec["cron"]
        else:
            expression = None
        if expression is not None:
            try:
                expression = parse_cron(expression)
            except ValueError as exc:
                logger.error("scheduled_job_disabled name=%s reason=%s", name, exc)
                return None
            return ("cron", expression)
        if spec["fixed_rate"] is not None:
            return ("fixed_rate", spec["fixed_rate"], spec["initial_delay"])
        return ("fixed_delay", spec["fixed_delay"], spec["initial_delay"])

    def _execute(self, spec):
        name = spec["name"]
        if self._job_lock is not None:
            try:
                acquired = self._job_lock.acquire(name)
            except Exception:
                logger.exception("scheduled_job_lock_failed name=%s", name)
                return
            if not acquired:
                logger.info("scheduled_job_skipped name=%s reason=lock_held", name)
                return
        try:
            if spec["pass_app"]:
                spec["fn"](self.app)
            else:
                spec["fn"]()
        except Exception:
            logger.exception("scheduled_job_failed name=%s", name)
        finally:
            if self._job_lock is not None:
                try:
                    self._job_lock.release(name)
                except Exception:
                    logger.exception("scheduled_job_unlock_failed name=%s", name)

    def _run(self, spec, plan):
        name = spec["name"]
        mode = plan[0]
        try:
            if mode == "cron":
                expression = plan[1]
                while not self._stop.is_set():
                    delay = seconds_until_cron(expression, self._current_now())
                    logger.info(
                        "scheduled_job_waiting name=%s cron=%r next_in_seconds=%.0f",
                        name, expression, delay,
                    )
                    if self._stop.wait(delay):
                        break
                    self._execute(spec)
            elif mode == "fixed_delay":
                interval, initial_delay = plan[1], plan[2]
                if initial_delay and self._stop.wait(initial_delay):
                    return
                while not self._stop.is_set():
                    self._execute(spec)
                    if self._stop.wait(interval):
                        break
            else:
                interval, initial_delay = plan[1], plan[2]
                if initial_delay and self._stop.wait(initial_delay):
                    return
                while not self._stop.is_set():
                    started = self._clock()
                    self._execute(spec)
                    remaining = max(0.0, interval - (self._clock() - started))
                    if self._stop.wait(remaining):
                        break
        except Exception:
            logger.exception("scheduled_job_loop_failed name=%s", name)
