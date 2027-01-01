"""Cookie attribute policy shared by web session adapters."""

from fastapi import Request


def cookie_attrs(request: Request) -> dict:
    base = getattr(request.app.state, "public_base_url", "") or ""
    return {
        "httponly": True,
        "samesite": "lax",
        "path": "/",
        "secure": request.url.scheme == "https" or base.lower().startswith("https://"),
    }
