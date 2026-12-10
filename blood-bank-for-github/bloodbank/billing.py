"""Hospital plans and payments.

Donors never pay and blood is never sold: hospitals pay for the software (Pro plan).
Online payment uses Paystack (free to set up; a small fee per payment). Without a Paystack key,
hospitals pay by bank transfer and the administrator confirms the payment by hand.
"""
import json
import secrets
import urllib.error
import urllib.request

from flask import current_app, url_for

from .models import AuditLog, Notification, Payment, db, utcnow

PAYSTACK_API = "https://api.paystack.co"


def paystack_configured():
    return bool(current_app.config.get("PAYSTACK_SECRET_KEY"))


def price(period):
    cfg = current_app.config
    return cfg["PRO_YEARLY_NGN"] if period == "yearly" else cfg["PRO_MONTHLY_NGN"]


def _paystack(method, path, payload=None):
    """Call the Paystack API and return its JSON reply. Tests replace this function."""
    req = urllib.request.Request(
        PAYSTACK_API + path, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {current_app.config['PAYSTACK_SECRET_KEY']}",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"status": False, "message": f"Paystack error {e.code}"}


def new_payment(hospital, period, method):
    p = Payment(hospital=hospital, period=period, amount_ngn=price(period), method=method,
                reference=f"DBB-{hospital.id}-{secrets.token_hex(6)}")
    db.session.add(p)
    db.session.flush()
    return p


def start_checkout(payment, callback_url):
    """Ask Paystack for a checkout page. Returns (url, error)."""
    reply = _paystack("POST", "/transaction/initialize", {
        "email": payment.hospital.user.email,
        "amount": payment.amount_ngn * 100,  # Paystack counts in kobo
        "currency": "NGN",
        "reference": payment.reference,
        "callback_url": callback_url,
        "metadata": {"hospital_id": payment.hospital_id, "period": payment.period},
    })
    if reply.get("status") and reply.get("data", {}).get("authorization_url"):
        return reply["data"]["authorization_url"], None
    return None, reply.get("message") or "Could not start the payment."


def verify_and_activate(payment):
    """Confirm with Paystack's servers (never trust the browser) and activate the plan. Returns (ok, message)."""
    if payment.status == "Paid":
        return True, "This payment was already confirmed."
    reply = _paystack("GET", f"/transaction/verify/{payment.reference}")
    data = reply.get("data") or {}
    if (reply.get("status") and data.get("status") == "success" and data.get("currency", "NGN") == "NGN"
            and int(data.get("amount", 0)) >= payment.amount_ngn * 100):
        activate(payment)
        return True, "Payment confirmed. Your hospital is now on the Pro plan."
    if data.get("status") in ("failed", "abandoned", "reversed"):
        payment.status = "Failed"
        db.session.commit()
    return False, "The payment was not completed. You have not been charged for Pro."


def _link(endpoint):
    """A page link for notifications; works inside a web request or outside (command line, scripts)."""
    from flask import has_request_context

    if has_request_context():
        return url_for(endpoint)
    with current_app.test_request_context():
        return url_for(endpoint)


def activate(payment, by_admin=False):
    """Mark a payment as paid and extend the hospital's Pro plan (caller does not need to commit)."""
    if payment.status == "Paid":
        return
    h = payment.hospital
    h.extend_pro(payment.days)
    payment.status = "Paid"
    payment.paid_at = utcnow()
    AuditLog.record("plan_payment", f"{h.name}: {payment.period} Pro, ₦{payment.amount_ngn:,} via {payment.method}"
                    f"{' (confirmed by admin)' if by_admin else ''}; ref {payment.reference}")
    Notification.send(h.user, f"Thank you! Your Pro plan is active until {h.plan_until:%d %b %Y}.",
                      _link("hospital.billing"), "success", email_subject="Your Pro plan is active")
    Notification.to_admins(f"{h.name} paid ₦{payment.amount_ngn:,} for {payment.period} Pro.",
                           _link("admin.payments"), "success")
    db.session.commit()
