"""Shared mutation-route pipeline: parse, act, and log."""

import logging

from fastapi import Request
from pydantic import ValidationError as PydanticValidationError

from ..backend.exceptions import ConflictError, DomainValidationError
from .dependencies import first_validation_message, redirect_to
from .log_paths import safe_log_path

logger = logging.getLogger("restaurant.actions")
ACTION_ERRORS = (PydanticValidationError, DomainValidationError, ConflictError, ValueError)


def _detail_text(detail) -> str:
    if not detail:
        return ""
    try:
        text = str(detail() if callable(detail) else detail).strip()
    except Exception:
        return ""
    return f" {text}" if text else ""


def run_action(
    request: Request,
    *,
    event: str,
    action,
    parse=None,
    actor: str | None = None,
    log=None,
    rejected_event: str | None = None,
    action_error_event: str | None = None,
    failure_event: str | None = None,
    failure_exceptions: tuple[type[Exception], ...] = (),
    parse_stage: str = "form",
    detail=None,
):
    log = log or logger
    client_ip = request.client.host if request.client else "unknown"
    actor_log = f" admin={actor!r}" if actor is not None else ""
    method = request.method
    path = safe_log_path(request)
    exceptions = ACTION_ERRORS + tuple(failure_exceptions)

    def rejected(exc, stage):
        if isinstance(exc, PydanticValidationError):
            message = first_validation_message(exc)
        else:
            message = str(exc) or "Invalid input."
        is_failure = stage == "action" and bool(failure_event) and isinstance(exc, failure_exceptions)
        if is_failure:
            name = failure_event
        elif stage == "action" and action_error_event:
            name = action_error_event
        else:
            name = rejected_event or f"{event}_rejected"
        args = (
            "%s - %s stage=%s%s method=%s path=%r%s error=%s",
            client_ip, name, stage, actor_log, method, path, _detail_text(detail), message,
        )
        if is_failure:
            log.error(*args, exc_info=True)
        else:
            log.warning(*args)
        return False, (exc, stage, message)

    data = None
    if parse is not None:
        try:
            data = parse()
        except exceptions as exc:
            return rejected(exc, parse_stage)
    try:
        result = action(data)
    except exceptions as exc:
        return rejected(exc, "action")
    log.info(
        "%s - %s%s method=%s path=%r%s",
        client_ip, event, actor_log, method, path, _detail_text(detail),
    )
    return True, result


def execute_action(
    request: Request,
    *,
    event: str,
    action,
    ok_path: str,
    ok_message: str | None = None,
    error_path: str | None = None,
    parse=None,
    actor: str | None = None,
    log=None,
    action_error_event: str | None = None,
    rejected_event: str | None = None,
    detail=None,
):
    target = error_path or ok_path
    ok, outcome = run_action(
        request,
        event=event,
        action=action,
        parse=parse,
        actor=actor,
        log=log,
        rejected_event=rejected_event,
        action_error_event=action_error_event,
        detail=detail,
    )
    if not ok:
        _exc, _stage, message = outcome
        return redirect_to(target, err=message)
    return redirect_to(ok_path, ok=ok_message)
