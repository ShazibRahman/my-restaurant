import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..dependencies import (
    admin_session,
    admin_url,
    AdminAuthSvc,
    AdminCtx,
    AuthzSvc,
    DbSession,
    is_admin,
)
from ..admin_session import AdminSession
from ..rendering import render

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


@router.get("/login")
def login_page(request: Request, session: DbSession, auth: AdminAuthSvc, authz: AuthzSvc):
    if is_admin(request, session):
        admin = admin_session(request, session)
        if admin is None:
            return render(request, "login.html", {"configured": auth.has_admins()})
        with session.begin():
            landing = authz.landing_path(admin)
        if landing is None:
            client_ip = request.client.host if request.client else "unknown"
            logger.warning(
                "%s - login_blocked user=%r reason=no_permissions stage=page",
                client_ip, admin.username,
            )
            return render(request, "login.html", {
                "configured": auth.has_admins(),
                "signed_in_as": admin.username,
                "login_error": "No admin pages are enabled for this account.",
            }, status_code=403)
        return RedirectResponse(admin_url(request, landing), status_code=303)
    return render(request, "login.html", {"configured": auth.has_admins()})


@router.post("/login")
def login(request: Request, session: DbSession, auth: AdminAuthSvc, authz: AuthzSvc,
          username: str = Form(""), password: str = Form("")):
    configured = auth.has_admins()
    client_ip = request.client.host if request.client else "unknown"
    clean_username = username.strip().lower()
    if len(clean_username) > 254 or len(password) > 128:
        logger.warning("%s - login_rejected reason=credential_length", client_ip)
        return render(request, "login.html", {
            "configured": configured, "username": clean_username[:254],
            "login_error": "Wrong email or password.",
        }, status_code=401)
    existing = admin_session(request, session)
    if (existing is not None
            and username.strip().lower() != existing.username.lower()):
        logger.warning(
            "%s - login_blocked user=%r reason=account_switch existing=%r",
            client_ip, username.strip().lower() or "(blank)", existing.username,
        )
        return render(request, "login.html", {
            "configured": configured,
            "username": username,
            "signed_in_as": existing.username,
            "login_error": "You are already signed in. Sign out before signing in with another account.",
        }, status_code=403)
    key = f"{client_ip}|{username.strip().lower() or '(blank)'}"
    locked_for = request.app.state.login_throttle.locked_for(key)
    if locked_for > 0:
        logger.warning(
            "%s - login_blocked user=%r retry_after=%s",
            client_ip, username.strip().lower() or "(blank)", locked_for,
        )
        response = render(request, "login.html", {
            "configured": configured,
            "username": username,
            "login_error": f"Too many attempts. Please try again in {locked_for} seconds.",
        }, status_code=429)
        response.headers["Retry-After"] = str(locked_for)
        return response
    user = auth.start_session(username, password)
    if user is None:
        throttle = request.app.state.login_throttle
        throttle.record_failure(key)
        clean_name = username.strip().lower() or "(blank)"
        logger.warning(
            "%s - login_failed user=%r",
            client_ip, clean_name,
        )
        if throttle.locked_for(key) > 0:
            logger.warning(
                "%s - login_throttle_engaged user=%r lock_seconds=%s",
                client_ip, clean_name, throttle.lock_seconds,
            )
        return render(request, "login.html", {
            "configured": configured,
            "username": username,
            "login_error": "Wrong email or password.",
        }, status_code=401)
    request.app.state.login_throttle.record_success(key)
    with session.begin():
        landing = authz.landing_path(user)
    if landing is None:
        logger.warning("%s - login_blocked user=%r reason=no_permissions", client_ip, user.username)
        return render(request, "login.html", {
            "configured": configured,
            "username": username,
            "login_error": "No admin pages are enabled for this account.",
        }, status_code=403)
    logger.info("%s - login_succeeded user=%r", client_ip, user.username)
    response = RedirectResponse(admin_url(request, landing), status_code=303)
    AdminSession.issue(request, response, user)
    return response


@router.post("/logout")
def logout(request: Request, session: DbSession, auth: AdminAuthSvc):
    admin = admin_session(request, session)
    if admin is not None:
        auth.bump_session_version(admin.id)
        logger.info("%s - logout user=%r", request.client.host if request.client else "unknown", admin.username)
    response = RedirectResponse(admin_url(request, "/login"), status_code=303)
    AdminSession.clear(request, response)
    return response


@router.post("/logout-all")
def logout_all(request: Request, ctx: AdminCtx, auth: AdminAuthSvc):
    auth.bump_session_version(ctx.admin.id)
    logger.info("%s - logout_all user=%r", request.client.host if request.client else "unknown", ctx.admin.username)
    response = RedirectResponse(admin_url(request, "/login"), status_code=303)
    AdminSession.clear(request, response)
    return response


@router.get("")
def admin_root(request: Request, ctx: AdminCtx):
    if ctx.landing_path is None:
        from ...backend.exceptions import ForbiddenError
        raise ForbiddenError("No admin pages are enabled for this account.")
    return RedirectResponse(admin_url(request, ctx.landing_path), status_code=303)
