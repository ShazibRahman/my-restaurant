"""Scheduled cleanup of orphaned image files (S3 or local uploads)."""

import fcntl
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime

from croniter import croniter

from ..repositories import MenuRepository

logger = logging.getLogger("restaurant.cleanup")
DEFAULT_CLEANUP_CRON = "0 3 * * *"
DEFAULT_GRACE_SECONDS = 3600


def parse_cleanup_cron(value: str | None) -> str:
    raw = DEFAULT_CLEANUP_CRON if value is None or not value.strip() else value
    expression = raw.strip()
    if len(expression.split()) != 5 or not croniter.is_valid(expression):
        raise ValueError(
            "IMAGE_CLEANUP_CRON must be a valid 5-field cron expression (e.g. '0 3 * * *')."
        )
    return expression


def cleanup_grace_seconds() -> float:
    raw = os.environ.get("IMAGE_CLEANUP_GRACE_SECONDS", str(DEFAULT_GRACE_SECONDS)).strip()
    try:
        value = float(raw)
        return value if value >= 0 else DEFAULT_GRACE_SECONDS
    except ValueError:
        return DEFAULT_GRACE_SECONDS


def seconds_until_next_run(expression: str, now: datetime | None = None) -> float:
    now = now or datetime.now()
    target = croniter(parse_cleanup_cron(expression), now).get_next(datetime)
    return max(0.0, (target - now).total_seconds())


@contextmanager
def _cleanup_lock(db_path: str):
    path = Path(db_path).with_name("image_cleanup.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def cleanup_orphan_images(app) -> dict:
    with _cleanup_lock(app.state.database.db_path) as acquired:
        if not acquired:
            logger.info("image_cleanup_skipped reason=lock_held")
            return {"referenced": 0, "removed": 0, "removed_names": [], "skipped": True}
        with app.state.database.new_session() as session:
            with session.begin():
                referenced = set(MenuRepository(session).list_image_files())
        removed = app.state.image_store.cleanup_orphans(
            referenced, grace_seconds=cleanup_grace_seconds()
        )
    logger.info(
        "image_cleanup referenced=%d removed=%d",
        len(referenced), len(removed),
    )
    return {"referenced": len(referenced), "removed": len(removed), "removed_names": removed}


def stop_image_cleanup_scheduler(app) -> None:
    stop = getattr(app.state, "image_cleanup_stop", None)
    thread = getattr(app.state, "image_cleanup_thread", None)
    if stop is not None:
        stop.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=2)
    app.state.image_cleanup_thread = None
    app.state.image_cleanup_stop = None


def start_image_cleanup_scheduler(app) -> threading.Thread | None:
    enabled = os.environ.get("IMAGE_CLEANUP_ENABLED", "true").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        return None
    existing = getattr(app.state, "image_cleanup_thread", None)
    if existing is not None and existing.is_alive():
        return existing
    try:
        expression = parse_cleanup_cron(os.environ.get("IMAGE_CLEANUP_CRON"))
    except ValueError as exc:
        logger.error("image_cleanup_disabled reason=%s", exc)
        return None
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            delay = seconds_until_next_run(expression)
            logger.info(
                "image_cleanup_scheduled cron=%r next_in_seconds=%.0f",
                expression, delay,
            )
            if stop.wait(delay):
                break
            try:
                cleanup_orphan_images(app)
            except RuntimeError as exc:
                logger.warning("image_cleanup_failed error=%s", exc)
            except Exception:
                logger.exception("image_cleanup_failed")

    thread = threading.Thread(target=loop, name="image-cleanup-scheduler", daemon=True)
    app.state.image_cleanup_thread = thread
    app.state.image_cleanup_stop = stop
    if hasattr(app, "add_event_handler"):
        app.add_event_handler("shutdown", lambda: stop_image_cleanup_scheduler(app))
    elif hasattr(app, "router") and hasattr(app.router, "add_event_handler"):
        app.router.add_event_handler("shutdown", lambda: stop_image_cleanup_scheduler(app))
    thread.start()
    return thread