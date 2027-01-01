"""Background delivery and cleanup for account password emails."""

import logging

from ..backend.services import AccountEmailService, AccountTokenService

logger = logging.getLogger("restaurant.auth")


def deliver_account_email(app, to: str, raw_token: str, purpose: str,
                          cooldown_key: str | None = None, cooldown=None) -> None:
    prefix = "password_setup" if purpose == "activation" else "password_reset"
    stage = "prepare"
    try:
        service = AccountEmailService(
            app.state.email_sender, app.state.templates,
            app.state.public_base_url, app.state.admin_path,
        )
        ttl_text = app.state.account_token_config.describe(purpose)
        stage = "send"
        if purpose == "activation":
            service.send_setup_link(to, raw_token, ttl_text)
        else:
            service.send_reset_link(to, raw_token, ttl_text)
        logger.info("%s_email_sent to=%r purpose=%s stage=send", prefix, to, purpose)
    except Exception as exc:
        detail = " ".join(str(exc).split())[:200]
        logger.error(
            "%s_email_failed to=%r purpose=%s stage=%s error_type=%s detail=%r",
            prefix, to, purpose, stage, type(exc).__name__, detail,
            exc_info=True,
        )
        try:
            with app.state.database.new_session() as session:
                AccountTokenService(
                    session, config=app.state.account_token_config,
                ).delete_token(raw_token, rollback_activation=purpose == "activation")
            logger.info(
                "%s_token_cleanup_succeeded to=%r purpose=%s stage=cleanup",
                prefix, to, purpose,
            )
        except Exception as cleanup_exc:
            cleanup_detail = " ".join(str(cleanup_exc).split())[:200]
            logger.error(
                "%s_cleanup_failed to=%r purpose=%s stage=cleanup "
                "error_type=%s detail=%r",
                prefix, to, purpose, type(cleanup_exc).__name__, cleanup_detail,
                exc_info=True,
            )
        if cooldown_key is not None:
            cooldown_state = cooldown if cooldown is not None else app.state.reset_cooldown
            try:
                cooldown_state.clear(cooldown_key)
                logger.info("%s_cooldown_cleared to=%r purpose=%s", prefix, to, purpose)
            except Exception as exc:
                logger.error(
                    "%s_cooldown_clear_failed to=%r purpose=%s error_type=%s",
                    prefix, to, purpose, type(exc).__name__,
                )
