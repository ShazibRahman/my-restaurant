"""Sanitize request paths for logs so the admin path value is never written."""


def safe_log_path(request) -> str:
    path = request.url.path
    if path.startswith("/t/"):
        return "/t/<token>"
    state = getattr(getattr(request, "app", None), "state", None)
    prefix = getattr(state, "admin_path", "") or ""
    if prefix and (path == prefix or path.startswith(prefix + "/")):
        return "<admin>" + path[len(prefix):]
    return path
