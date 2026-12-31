import logging
import os

from .email_sender import EmailSender
from .smtp_email_sender import SmtpEmailSender

logger = logging.getLogger("restaurant.email")


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    logger.warning("email_invalid_bool name=%s value=%r using=%s", name, raw, default)
    return default


def _timeout_env(default: float = 20.0) -> float:
    raw = os.environ.get("SMTP_TIMEOUT_SECONDS", "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if value <= 0:
        logger.warning("email_invalid_timeout value=%r using=%s", raw, default)
        return default
    return value


def build_email_sender_from_env() -> EmailSender | None:
    backend = os.environ.get("EMAIL_BACKEND", "disabled").strip().lower() or "disabled"
    if backend in {"disabled", "off", "false", "0", "none"}:
        return None
    if backend != "smtp":
        logger.warning("email_disabled reason=unknown_backend backend=%r", backend)
        return None
    required = ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL")
    values = {name: os.environ.get(name, "").strip() for name in required}
    missing = [name for name in required if not values[name]]
    if missing:
        logger.warning("email_disabled reason=missing_config missing=%s", ",".join(missing))
        return None
    try:
        port = int(values["SMTP_PORT"])
    except ValueError:
        port = 0
    if not (1 <= port <= 65535):
        logger.warning("email_disabled reason=invalid_port port=%r", values["SMTP_PORT"])
        return None
    sender = SmtpEmailSender(
        host=values["SMTP_HOST"],
        port=port,
        username=values["SMTP_USERNAME"],
        password=values["SMTP_PASSWORD"],
        from_email=values["SMTP_FROM_EMAIL"],
        from_name=os.environ.get("SMTP_FROM_NAME", "").strip() or "My Restaurant",
        starttls=_bool_env("SMTP_STARTTLS", True),
        use_ssl=_bool_env("SMTP_USE_SSL", False),
        timeout=_timeout_env(),
        category_header=os.environ.get("EMAIL_CATEGORY_HEADER", "").strip(),
        category=os.environ.get("EMAIL_CATEGORY", "").strip(),
    )
    logger.info("email_enabled backend=smtp host=%s port=%s", values["SMTP_HOST"], port)
    return sender
