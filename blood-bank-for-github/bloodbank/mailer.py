"""Email alerts.

Email is sent through any SMTP server; a free Gmail account works (see README, "Email alerts").
Settings come from environment variables:

    MAIL_USERNAME   the Gmail address, e.g. mybloodbank@gmail.com
    MAIL_PASSWORD   a Gmail *app password* (16 letters), not the normal password
    MAIL_SERVER     default smtp.gmail.com
    MAIL_PORT       default 587
    SITE_URL        public address used for links in emails, e.g. https://you.pythonanywhere.com

If MAIL_USERNAME / MAIL_PASSWORD are not set, every email is still recorded in the
Email outbox page (status "Not sent: email not set up") so nothing is lost and the
feature can be demonstrated offline.
"""
import smtplib
import threading
from email.message import EmailMessage

from flask import current_app, has_request_context, request

from .models import EmailLog, db

UNDELIVERABLE_SUFFIXES = (".local", ".test", ".example", ".invalid", "@example.com")


def email_configured(app=None):
    cfg = (app or current_app).config
    return bool(cfg.get("MAIL_USERNAME") and cfg.get("MAIL_PASSWORD"))


def _site_url():
    url = current_app.config.get("SITE_URL")
    if url:
        return url.rstrip("/")
    if has_request_context():
        return request.host_url.rstrip("/")
    return ""


def queue_email(to, subject, message, link=None):
    """Record an email; it is sent in the background after the current request finishes."""
    if not to:
        return
    body = f"{message}\n\n"
    if link:
        body += f"Open: {_site_url()}{link}\n\n"
    body += "Digital Blood Bank\nYou can turn off donor email alerts on your profile page."
    status = "Pending"
    if not email_configured():
        status = "Not sent: email not set up"
    elif to.lower().endswith(UNDELIVERABLE_SUFFIXES):
        status = "Not sent: demo address"
    db.session.add(EmailLog(to_address=to, subject=subject[:200], body=body, status=status))


def _send_ids(app, ids):
    with app.app_context():
        cfg = app.config
        try:
            server = smtplib.SMTP(cfg.get("MAIL_SERVER", "smtp.gmail.com"), int(cfg.get("MAIL_PORT", 587)), timeout=20)
            server.starttls()
            server.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
        except Exception as e:  # noqa: BLE001 - record any connection/login failure
            for row in EmailLog.query.filter(EmailLog.id.in_(ids)):
                row.status, row.error = "Failed", str(e)[:255]
            db.session.commit()
            return
        for row in EmailLog.query.filter(EmailLog.id.in_(ids)):
            try:
                msg = EmailMessage()
                msg["From"] = cfg.get("MAIL_SENDER") or cfg["MAIL_USERNAME"]
                msg["To"] = row.to_address
                msg["Subject"] = row.subject
                msg.set_content(row.body)
                server.send_message(msg)
                row.status = "Sent"
            except Exception as e:  # noqa: BLE001
                row.status, row.error = "Failed", str(e)[:255]
        server.quit()
        db.session.commit()


def flush_pending(app):
    """Hand any pending emails to a background thread (called after each request)."""
    if not email_configured(app) or app.config.get("TESTING"):
        return
    rows = EmailLog.query.filter_by(status="Pending").limit(200).all()
    if not rows:
        return
    for r in rows:
        r.status = "Sending"
    db.session.commit()
    threading.Thread(target=_send_ids, args=(app, [r.id for r in rows]), daemon=True).start()
