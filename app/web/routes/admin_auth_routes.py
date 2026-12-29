import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..dependencies import (
    admin_session,
    admin_url,
    AdminAuthSvc,
    AdminCtx,
    DbSession,
    is_admin,
    render,
)
from ..admin_session import AdminSession

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


@router.get("/login")
def login_page(request: Request, session: DbSession, auth: AdminAuthSvc):
    if is_admin(request, session):
        return RedirectResponse(admin_url(request, "/orders"), status_code=303)
    return render(request, session, "login.html", {"configured": auth.has_admins()})


@router.post("/login")
def login(request: Request, session: DbSession, auth: AdminAuthSvc,
          username: str = Form(""), password: str = Form("")):
    configured = auth.has_admins()
    client_ip = request.client.host if request.client else "unknown"
    key = f"{client_ip}|{username.strip().lower() or '(blank)'}"
    locked_for = request.app.state.login_throttle.locked_for(key)
    if locked_for > 0:
        logger.warning(
            "login_blocked user=%r ip=%s retry_after=%s",
            username.strip().lower() or "(blank)", client_ip, locked_for,
        )
        return render(request, session, "login.html", {
            "configured": configured,
            "login_error": f"Too many attempts. Please try again in {locked_for} seconds.",
        }, status_code=429)
    user = auth.start_session(username, password)
    if user is None:
        request.app.state.login_throttle.record_failure(key)
        logger.warning(
            "login_failed user=%r ip=%s",
            username.strip().lower() or "(blank)", client_ip,
        )
        return render(request, session, "login.html", {
            "configured": configured,
            "login_error": "Wrong username or password.",
        }, status_code=401)
    request.app.state.login_throttle.record_success(key)
    logger.info("login_succeeded user=%r ip=%s", user.username, client_ip)
    response = RedirectResponse(admin_url(request, "/orders"), status_code=303)
    AdminSession.issue(request, response, user)
    return response


@router.post("/logout")
def logout(request: Request, session: DbSession, auth: AdminAuthSvc):
    admin = admin_session(request, session)
    if admin is not None:
        auth.bump_session_version(admin.id)
        logger.info("logout user=%r ip=%s", admin.username, request.client.host if request.client else "unknown")
    response = RedirectResponse(admin_url(request, "/login"), status_code=303)
    AdminSession.clear(response)
    return response


@router.post("/logout-all")
def logout_all(request: Request, ctx: AdminCtx, auth: AdminAuthSvc):
    auth.bump_session_version(ctx.admin.id)
    logger.info("logout_all user=%r ip=%s", ctx.admin.username, request.client.host if request.client else "unknown")
    response = RedirectResponse(admin_url(request, "/login"), status_code=303)
    AdminSession.clear(response)
    return response


@router.get("")
def admin_root(request: Request, ctx: AdminCtx):
    return RedirectResponse(admin_url(request, "/orders"), status_code=303)
