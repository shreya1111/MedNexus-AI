"""
Outgoing email.

Sends plain-text messages over SMTP. With ``SMTP_HOST`` unset nothing is sent:
in development the message is logged (so the reset/verification link can be
copied from the console); in production a warning is logged and the link is
**not** written to the logs, because it is a credential.
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage

from starlette.concurrency import run_in_threadpool

from app.core.config import settings

logger = logging.getLogger(__name__)


def _send_sync(to: str, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)

    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
        if settings.SMTP_STARTTLS:
            smtp.starttls(context=ssl.create_default_context())
        if settings.SMTP_USER:
            smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        smtp.send_message(message)


async def send_email(to: str, subject: str, body: str) -> bool:
    """
    Send an email. Never raises: callers must not leak delivery failures to
    unauthenticated users (it would reveal whether an address is registered).

    Returns True if the message was handed to the SMTP server.
    """
    if not settings.SMTP_HOST:
        if settings.is_production:
            logger.warning("email_not_sent_smtp_not_configured", extra={"subject": subject})
        else:
            logger.info("email_not_sent_smtp_not_configured (dev) to=%s subject=%s\n%s", to, subject, body)
        return False

    try:
        await run_in_threadpool(_send_sync, to, subject, body)
        return True
    except Exception:
        logger.exception("email_send_failed", extra={"subject": subject})
        return False
