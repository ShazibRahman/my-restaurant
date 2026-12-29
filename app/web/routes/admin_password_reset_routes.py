"""Admin forgot/reset password routes."""

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Request

from ...backend.emailing import InlineImage
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import DomainValidationError
from ...backend.schemas import ForgotPasswordIn, PasswordResetIn
from ...backend.services import PasswordResetService
from ..dependencies import (
    STATIC_DIR,
    admin_url,
    DbSession,
    PasswordResetSvc,
    first_validation_message,
    redirect_to,
    render,
)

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
    return _no_store(render(request, session, "forgot_password.html"))


@router.post("/forgot-password")
def forgot_password(request: Request, session: DbSession, resets: PasswordResetSvc,
                    background_tasks: BackgroundTasks, email: str = Form("")):
    _ensure_enabled(request)
    client_ip = request.client.host if request.client else "unknown"
    try:
        data = ForgotPasswordIn(email=email)
    except PydanticValidationError as exc:
        logger.warning("password_reset_rejected stage=validation ip=%s", client_ip)
        return redirect_to(admin_url(request, "/forgot-password"), err=first_validation_message(exc))
    logger.info("password_reset_requested email=%r ip=%s", data.email, client_ip)
    retry_after = request.app.state.password_reset_limiter.check(
        f"{client_ip}|{data.email}", is_write=True
    )
    if retry_after:
        logger.warning(
            "password_reset_rate_limited email=%r ip=%s retry_after=%s",
            data.email, client_ip, retry_after,
        )
        response = render(request, session, "forgot_password.html", {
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
            logger.info("password_reset_skipped reason=no_matching_admin email=%r ip=%s",
                        data.email, client_ip)
            remaining = cooldown.remaining(cooldown_key)
        else:
            user, raw_token = result
            base = request.app.state.public_base_url.rstrip("/")
            reset_url = f"{base}{admin_url(request, '/reset-password')}?{urlencode({'token': raw_token})}"
            background_tasks.add_task(
                _deliver_reset_email, request.app, user.username, reset_url, raw_token, cooldown_key
            )
            logger.info("password_reset_email_queued to=%r ip=%s", user.username, client_ip)
            remaining = cooldown.remaining(cooldown_key)
    else:
        logger.info("password_reset_cooldown_active email=%r ip=%s remaining=%s",
                    data.email, client_ip, remaining)
    response = render(request, session, "forgot_password.html", {
        "ok": "If that email is registered, a password reset link has been sent.",
        "cooldown_remaining": remaining,
    })
    return _no_store(response)


@router.get("/reset-password")
def reset_password_page(request: Request, session: DbSession, resets: PasswordResetSvc,
                        token: str = ""):
    _ensure_enabled(request)
    if not resets.validate_token(token):
        client_ip = request.client.host if request.client else "unknown"
        logger.warning("password_reset_token_rejected stage=view ip=%s", client_ip)
        response = render(request, session, "reset_password.html", {
            "valid": False,
            "err": "This reset link is invalid or has expired.",
        }, status_code=400)
        return _no_store(response)
    return _no_store(render(request, session, "reset_password.html", {"valid": True, "token": token}))


@router.post("/reset-password")
def reset_password(request: Request, session: DbSession, resets: PasswordResetSvc,
                   token: str = Form(""), new_password: str = Form(""),
                   confirm_password: str = Form("")):
    _ensure_enabled(request)
    client_ip = request.client.host if request.client else "unknown"
    try:
        data = PasswordResetIn(new_password=new_password, confirm_password=confirm_password)
    except PydanticValidationError as exc:
        logger.warning("password_reset_rejected stage=form ip=%s", client_ip)
        response = render(request, session, "reset_password.html", {
            "valid": resets.validate_token(token),
            "token": token,
            "err": first_validation_message(exc),
        }, status_code=400)
        return _no_store(response)
    try:
        updated = resets.reset_password(token, data.new_password)
    except DomainValidationError as exc:
        logger.warning("password_reset_failed ip=%s error=%s", client_ip, exc)
        response = render(request, session, "reset_password.html", {
            "valid": False,
            "err": str(exc),
        }, status_code=400)
        return _no_store(response)
    logger.info("password_reset_succeeded user=%r ip=%s", updated.username, client_ip)
    return redirect_to(
        admin_url(request, "/login"),
        ok="Password reset. Sign in with your new password.",
    )
