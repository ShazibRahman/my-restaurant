"""Background delivery and cleanup for account password emails."""

import logging

from ..backend.services import AccountEmailService, AccountTokenService

logger = logging.getLogger("restaurant.auth")


def deliver_account_email(app, to: str, raw_token: str, purpose: str,
                          cooldown_key: str | None = None, cooldown=None) -> None:
    prefix = "password_setup" if purpose == "activation" else "password_reset"
    try:
        service = AccountEmailService(
            app.state.email_sender, app.state.templates,
            app.state.public_base_url, app.state.admin_path,
        )
        ttl_text = app.state.account_token_config.describe(purpose)
        if purpose == "activation":
            service.send_setup_link(to, raw_token, ttl_text)
        else:
            service.send_reset_link(to, raw_token, ttl_text)
        logger.info("%s_email_sent to=%r", prefix, to)
    except Exception as exc:
        logger.warning("%s_email_failed error=%s", prefix, type(exc).__name__)
        try:
            with app.state.database.new_session() as session:
                AccountTokenService(
                    session, config=app.state.account_token_config,
                ).delete_token(raw_token)
            logger.info("%s_token_cleanup_succeeded", prefix)
        except Exception as cleanup_exc:
            logger.warning("%s_cleanup_failed error=%s", prefix, type(cleanup_exc).__name__)
        if cooldown_key is not None:
            cooldown_state = cooldown if cooldown is not None else app.state.reset_cooldown
            cooldown_state.clear(cooldown_key)
            logger.info("%s_cooldown_cleared", prefix)
