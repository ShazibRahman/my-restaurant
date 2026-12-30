"""Shared mutation-route pipeline: parse, act, and log."""

import logging

from fastapi import Request
from pydantic import ValidationError as PydanticValidationError

from ..backend.exceptions import ConflictError, DomainValidationError
from .dependencies import first_validation_message, redirect_to

logger = logging.getLogger("restaurant.actions")
ACTION_ERRORS = (PydanticValidationError, DomainValidationError, ConflictError, ValueError)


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
):
    log = log or logger
    client_ip = request.client.host if request.client else "unknown"
    actor_log = f" admin={actor!r}" if actor is not None else ""
    exceptions = ACTION_ERRORS + tuple(failure_exceptions)

    def rejected(exc, stage):
        if isinstance(exc, PydanticValidationError):
            message = first_validation_message(exc)
        else:
            message = str(exc) or "Invalid input."
        if stage == "action" and failure_event and isinstance(exc, failure_exceptions):
            name = failure_event
        elif stage == "action" and action_error_event:
            name = action_error_event
        else:
            name = rejected_event or f"{event}_rejected"
        log.warning(
            "%s - %s stage=%s%s error=%s",
            client_ip, name, stage, actor_log, message,
        )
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
    log.info("%s - %s%s", client_ip, event, actor_log)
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
    )
    if not ok:
        _exc, _stage, message = outcome
        return redirect_to(target, err=message)
    return redirect_to(ok_path, ok=ok_message)
