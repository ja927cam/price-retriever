"""Outbound email for price alerts.

Two transports, chosen by environment:

1. SMTP (preferred, container-friendly): MAIL_HOST, MAIL_PORT, MAIL_USER, MAIL_PASSWORD,
   MAIL_FROM, MAIL_TLS.
2. Fallback: the `msmtp` binary with an existing account, for host-side development.

If neither is configured, sending raises EmailNotConfigured and the caller records the alert
as failed rather than pretending it was delivered.
"""
import asyncio
import os
import smtplib
from email.message import EmailMessage


class EmailNotConfigured(RuntimeError):
    pass


def _smtp_config() -> dict | None:
    host = os.getenv("MAIL_HOST")
    if not host:
        return None
    return {
        "host": host,
        "port": int(os.getenv("MAIL_PORT", "587")),
        "user": os.getenv("MAIL_USER"),
        "password": os.getenv("MAIL_PASSWORD"),
        "sender": os.getenv("MAIL_FROM", os.getenv("MAIL_USER", "")),
        "tls": os.getenv("MAIL_TLS", "starttls").lower(),   # starttls | ssl | none
    }


def _build(subject: str, body: str, sender: str, recipients: list[str]) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(body)
    return msg


def _send_smtp(cfg: dict, msg: EmailMessage, recipients: list[str]) -> None:
    if cfg["tls"] == "ssl":
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=20)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=20)
    try:
        if cfg["tls"] == "starttls":
            server.starttls()
        if cfg["user"] and cfg["password"]:
            server.login(cfg["user"], cfg["password"])
        server.send_message(msg, from_addr=cfg["sender"], to_addrs=recipients)
    finally:
        try:
            server.quit()
        except Exception:
            pass


async def send_email(subject: str, body: str, recipients: list[str]) -> str:
    """Send one email. Returns a short transport description; raises on failure."""
    if not recipients:
        raise ValueError("no recipients")
    cfg = _smtp_config()

    if cfg:
        msg = _build(subject, body, cfg["sender"], recipients)
        await asyncio.to_thread(_send_smtp, cfg, msg, recipients)
        return f"smtp:{cfg['host']}"

    # host-side fallback
    account = os.getenv("MAIL_MSMTP_ACCOUNT", "default")
    sender = os.getenv("MAIL_FROM", "price-retriever@localhost")
    msg = _build(subject, body, sender, recipients)
    payload = msg.as_bytes()
    proc = await asyncio.create_subprocess_exec(
        "msmtp", "-a", account, *recipients,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate(payload)
    if proc.returncode != 0:
        raise EmailNotConfigured(
            "no MAIL_HOST configured and msmtp failed: "
            + (err.decode(errors="ignore")[:200] or "unknown error")
        )
    return f"msmtp:{account}"


def digest_body(hits: list[dict]) -> str:
    """One email listing everything currently at or below target."""
    lines = [f"{len(hits)} watched item(s) are at or below your target price.", ""]
    for w in hits:
        lines += [
            f"- {w['product']}",
            f"  {w['store']}: £{w['last_price']:.2f}  (target £{w['target_price']:.2f}, "
            f"{w['saving']:.2f} under, {w['pct']}% below)",
            f"  {w.get('url') or ''}",
            "",
        ]
    lines += ["Prices checked continuously; this digest is sent once a day.",
              "Delete a watch to stop it being included."]
    return "\n".join(lines)


def alert_body(watch: dict, price: float) -> str:
    return f"""Price alert

Product:   {watch['product']}
Retailer:  {watch['store']}
Price now: £{price:.2f}
Target:    £{watch['target_price']:.2f}
Product page: {watch.get('url') or 'n/a'}
Checked:   {watch.get('last_checked_at')}

Watch #{watch['id']}. Alerts stop when you delete the watch.
"""
