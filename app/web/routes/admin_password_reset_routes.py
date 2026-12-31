"""Super Admin recovery plus account setup/reset token pages."""

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Request

from ...backend.schemas import ForgotPasswordIn, PasswordResetIn
from ..dependencies import (
    AccountTokenSvc,
    admin_url,
    DbSession,
    redirect_to,
)
from ..account_email_tasks import deliver_account_email
from ..form_action import run_action
from ..rendering import render

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


def _ensure_enabled(request: Request) -> None:
    if getattr(request.app.state, "email_sender", None) is None:
        raise HTTPException(status_code=404, detail="Not found.")


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _token_rate_limited(request: Request, *, stage: str) -> int:
    client_ip = request.client.host if request.client else "unknown"
    retry_after = request.app.state.password_reset_limiter.check(
        f"token|{client_ip}", is_write=request.method not in ("GET", "HEAD")
    )
    if retry_after:
        logger.warning(
            "%s - password_reset_rate_limited stage=%s retry_after=%s",
            client_ip, stage, retry_after,
        )
    return retry_after


@router.get("/forgot-password")
def forgot_password_page(request: Request, session: DbSession):
    _ensure_enabled(request)
    return _no_store(render(request, "forgot_password.html"))


@router.post("/forgot-password")
def forgot_password(request: Request, session: DbSession, resets: AccountTokenSvc,
                    background_tasks: BackgroundTasks, email: str = Form("")):
    _ensure_enabled(request)
    client_ip = request.client.host if request.client else "unknown"

    def parse():
        return ForgotPasswordIn(email=email)

    def action(data):
        retry_after = request.app.state.password_reset_limiter.check(
            f"{client_ip}|{data.email}", is_write=True
        )
        if retry_after:
            logger.warning(
                "%s - password_reset_rate_limited email=%r retry_after=%s",
                client_ip, data.email, retry_after,
            )
            response = render(request, "forgot_password.html", {
                "err": f"Too many attempts. Please try again in {retry_after} seconds.",
            }, status_code=429)
            response.headers["Retry-After"] = str(retry_after)
            return _no_store(response)
        cooldown_key = f"{client_ip}|{data.email}"
        cooldown = request.app.state.reset_cooldown
        remaining = cooldown.try_start(cooldown_key)
        if remaining == 0:
            remaining = cooldown.remaining(cooldown_key)
            try:
                result = resets.create_super_admin_reset(
                    data.email, client_ip=client_ip,
                    user_agent=request.headers.get("user-agent"),
                )
            except Exception:
                logger.exception(
                    "%s - password_reset_failed stage=create_token email=%r",
                    client_ip, data.email,
                )
                try:
                    cooldown.clear(cooldown_key)
                except Exception as exc:
                    logger.error(
                        "%s - password_reset_cooldown_clear_failed email=%r error_type=%s",
                        client_ip, data.email, type(exc).__name__,
                    )
                raise
            if result is None:
                logger.info(
                    "%s - password_reset_skipped reason=no_active_super_admin email=%r scope=super_admin",
                    client_ip, data.email,
                )
                remaining = cooldown.remaining(cooldown_key)
            else:
                user, raw_token = result
                background_tasks.add_task(
                    deliver_account_email, request.app, user.username, raw_token,
                    "reset", cooldown_key,
                )
                logger.info("%s - password_reset_email_queued to=%r", client_ip, user.username)
        else:
            logger.info("%s - password_reset_cooldown_active email=%r remaining=%s",
                        client_ip, data.email, remaining)
        response = render(request, "forgot_password.html", {
            "ok": "If that email is registered, a password reset link has been sent.",
            "cooldown_remaining": remaining,
        })
        return _no_store(response)

    ok, outcome = run_action(
        request, event="password_reset_requested", parse=parse, action=action,
        log=logger, rejected_event="password_reset_rejected", parse_stage="validation",
    )
    if not ok:
        _exc, _stage, message = outcome
        return redirect_to(admin_url(request, "/forgot-password"), err=message)
    return outcome


@router.get("/reset-password")
def reset_password_page(request: Request, session: DbSession, resets: AccountTokenSvc,
                        token: str = ""):
    retry_after = _token_rate_limited(request, stage="view")
    if retry_after:
        response = render(request, "reset_password.html", {
            "valid": False,
            "err": f"Too many attempts. Please try again in {retry_after} seconds.",
        }, status_code=429)
        response.headers["Retry-After"] = str(retry_after)
        return _no_store(response)
    if not resets.validate_token(token):
        client_ip = request.client.host if request.client else "unknown"
        logger.warning(
            "%s - password_reset_token_rejected stage=view token_present=%s",
            client_ip, bool(token),
        )
        response = render(request, "reset_password.html", {
            "valid": False,
            "err": "This reset link is invalid or has expired.",
        }, status_code=400)
        return _no_store(response)
    return _no_store(render(request, "reset_password.html", {"valid": True, "token": token}))


@router.post("/reset-password")
def reset_password(request: Request, session: DbSession, resets: AccountTokenSvc,
                   token: str = Form(""), new_password: str = Form(""),
                   confirm_password: str = Form("")):
    retry_after = _token_rate_limited(request, stage="submit")
    if retry_after:
        response = render(request, "reset_password.html", {
            "valid": False,
            "err": f"Too many attempts. Please try again in {retry_after} seconds.",
        }, status_code=429)
        response.headers["Retry-After"] = str(retry_after)
        return _no_store(response)

    def parse():
        return PasswordResetIn(new_password=new_password, confirm_password=confirm_password)

    def action(data):
        client_ip = request.client.host if request.client else None
        return resets.set_password(
            token, data.new_password, client_ip=client_ip,
            user_agent=request.headers.get("user-agent"),
        )

    ok, outcome = run_action(
        request, event="password_reset_succeeded", parse=parse, action=action,
        log=logger, rejected_event="password_reset_rejected",
        action_error_event="password_reset_failed",
    )
    if not ok:
        _exc, stage, message = outcome
        response = render(request, "reset_password.html", {
            "valid": resets.validate_token(token) if stage == "form" else False,
            "token": token,
            "err": message,
        }, status_code=400)
        return _no_store(response)
    return redirect_to(
        admin_url(request, "/login"),
        ok="Password reset. Sign in with your new password.",
    )
