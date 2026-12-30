"""Admin forgot/reset password routes."""

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Request

from ...backend.emailing import InlineImage
from ...backend.schemas import ForgotPasswordIn, PasswordResetIn
from ...backend.services import PasswordResetService
from ..dependencies import (
    admin_url,
    DbSession,
    PasswordResetSvc,
    redirect_to,
)
from ..form_action import run_action
from ..rendering import STATIC_DIR, render

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


def _ensure_enabled(request: Request) -> None:
    if getattr(request.app.state, "email_sender", None) is None:
        raise HTTPException(status_code=404, detail="Not found.")


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _deliver_reset_email(app, to: str, reset_url: str, raw_token: str, cooldown_key: str) -> None:
    try:
        text = (
            "Hi,\n\n"
            "We received a request to reset the password for the My Restaurant admin account.\n\n"
            f"Reset your password within 30 minutes: {reset_url}\n\n"
            "This link can be used once. If you did not request this reset, you can safely "
            "ignore this email — your password will not change.\n\n"
            "— My Restaurant"
        )
        html = app.state.templates.env.get_template("email/password_reset.html").render(
            reset_url=reset_url
        )
        logo_path = STATIC_DIR / "logo.png"
        inline_images = []
        if logo_path.exists():
            inline_images.append(InlineImage(
                content_id="brand-logo", data=logo_path.read_bytes(), filename="logo.png",
            ))
        app.state.email_sender.send(
            to, "Reset your My Restaurant admin password", text, html=html,
            inline_images=inline_images,
        )
        logger.info("password_reset_email_sent to=%r", to)
    except Exception as exc:
        logger.warning("password_reset_email_failed error=%s", type(exc).__name__)
        try:
            with app.state.database.new_session() as session:
                PasswordResetService(session).delete_reset(raw_token)
            logger.info("password_reset_token_cleanup_succeeded")
        except Exception as cleanup_exc:
            logger.warning("password_reset_cleanup_failed error=%s", type(cleanup_exc).__name__)
        app.state.reset_cooldown.clear(cooldown_key)
        logger.info("password_reset_cooldown_cleared")


@router.get("/forgot-password")
def forgot_password_page(request: Request, session: DbSession):
    _ensure_enabled(request)
    return _no_store(render(request, "forgot_password.html"))


@router.post("/forgot-password")
def forgot_password(request: Request, session: DbSession, resets: PasswordResetSvc,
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
            result = resets.create_reset(data.email)
            if result is None:
                logger.info("%s - password_reset_skipped reason=no_matching_admin email=%r",
                            client_ip, data.email)
                remaining = cooldown.remaining(cooldown_key)
            else:
                user, raw_token = result
                base = request.app.state.public_base_url.rstrip("/")
                reset_url = f"{base}{admin_url(request, '/reset-password')}?{urlencode({'token': raw_token})}"
                background_tasks.add_task(
                    _deliver_reset_email, request.app, user.username, reset_url, raw_token, cooldown_key
                )
                logger.info("%s - password_reset_email_queued to=%r", client_ip, user.username)
                remaining = cooldown.remaining(cooldown_key)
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
def reset_password_page(request: Request, session: DbSession, resets: PasswordResetSvc,
                        token: str = ""):
    _ensure_enabled(request)
    if not resets.validate_token(token):
        client_ip = request.client.host if request.client else "unknown"
        logger.warning("%s - password_reset_token_rejected stage=view", client_ip)
        response = render(request, "reset_password.html", {
            "valid": False,
            "err": "This reset link is invalid or has expired.",
        }, status_code=400)
        return _no_store(response)
    return _no_store(render(request, "reset_password.html", {"valid": True, "token": token}))


@router.post("/reset-password")
def reset_password(request: Request, session: DbSession, resets: PasswordResetSvc,
                   token: str = Form(""), new_password: str = Form(""),
                   confirm_password: str = Form("")):
    _ensure_enabled(request)

    def parse():
        return PasswordResetIn(new_password=new_password, confirm_password=confirm_password)

    def action(data):
        return resets.reset_password(token, data.new_password)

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
