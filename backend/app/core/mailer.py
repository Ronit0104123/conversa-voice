"""
Outbound email (demo-request notifications) over SMTP.

Defaults to Gmail: set SMTP_USER (the Gmail address) and SMTP_PASSWORD (a Google
"app password", not the account password) in .env. Without them, mail is skipped
and leads are still saved in the database.
"""
from __future__ import annotations

import asyncio
import os
import smtplib
from email.message import EmailMessage
from typing import Optional

import structlog

logger = structlog.get_logger(__name__)


def mail_configured() -> bool:
    return bool(os.getenv("SMTP_USER") and os.getenv("SMTP_PASSWORD"))


def _send_sync(to: str, subject: str, body: str, reply_to: Optional[str]) -> None:
    user = os.environ["SMTP_USER"]
    msg = EmailMessage()
    msg["From"] = f"{os.getenv('SMTP_FROM_NAME', 'Conversa')} <{user}>"
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "465"))
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as s:
            s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as s:
            s.starttls()
            s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)


async def send_mail(to: str, subject: str, body: str, reply_to: Optional[str] = None) -> bool:
    """Send one plain-text email. Never raises; returns whether it was sent."""
    if not mail_configured():
        logger.warning("mail.not_configured", subject=subject)
        return False
    try:
        await asyncio.to_thread(_send_sync, to, subject, body, reply_to)
        return True
    except Exception as e:  # bad credentials, network, ...
        logger.error("mail.failed", subject=subject, error=str(e))
        return False


async def notify_new_lead(lead: dict) -> None:
    """Email the team about a demo request, and confirm to the requester."""
    team = os.getenv("LEADS_NOTIFY_EMAIL") or os.getenv("SMTP_USER") or ""
    lines = [f"{k.replace('_', ' ').title()}: {v}" for k, v in lead.items() if v]
    if team:
        await send_mail(
            team,
            f"New demo request: {lead.get('name')} ({lead.get('organization') or 'no org'})",
            "Someone booked a demo on the website.\n\n" + "\n".join(lines) + "\n\nReply to this email to reach them.",
            reply_to=lead.get("email"),
        )
    first = (lead.get("name") or "there").split()[0]
    await send_mail(
        lead["email"],
        "Thanks for booking a Conversa demo",
        f"Hi {first},\n\n"
        "Thanks for your interest in Conversa. We'll reach out within one business day to find a time "
        "for your demo. In 30 minutes we'll set the agent up with your clinic's hours, doctors and "
        "common calls, and you'll hear it answer live.\n\n"
        "If you'd like to share anything beforehand (call volumes, scheduling software, languages your "
        "patients speak), just reply to this email.\n\n"
        "Ronit\nConversa",
        reply_to=team or None,
    )
