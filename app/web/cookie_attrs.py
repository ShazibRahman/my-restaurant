"""Cookie attribute policy shared by web session adapters."""

from fastapi import Request


def cookie_attrs(request: Request) -> dict:
    return {
        "httponly": True,
        "samesite": "lax",
        "path": "/",
        "secure": request.url.scheme == "https",
    }
