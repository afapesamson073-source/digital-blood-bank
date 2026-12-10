"""Hospital plans and payments: limits, Pro-only features, bank transfer and Paystack flows."""
from datetime import date, timedelta

from bloodbank import billing
from bloodbank.models import EmailLog, Hospital, Notification, Payment, User, db
from test_app import app, client, login, register_hospital  # noqa: F401


def hospital(client, pro=False):
    register_hospital(client)
    h = Hospital.query.one()
    h.is_verified = True
    if pro:
        h.plan, h.plan_until = "pro", date.today() + timedelta(days=10)
    db.session.commit()
    return h


def request_blood(client, urgency="Routine"):
    return client.post("/hospital/requests/new", data={"blood_group": "O+", "units": 1, "urgency": urgency},
                       follow_redirects=True)


def as_admin(client):
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")


# ----------------------------------------------------------------- limits & Pro features
def test_free_plan_limits_routine_requests_but_never_emergencies(app, client):
    h = hospital(client)
    for _ in range(3):
        request_blood(client)
    r = request_blood(client, "Urgent")
    assert b"used up" in r.data and len(h.requests) == 3
    r = request_blood(client, "Emergency")
    assert b"submitted" in r.data and len(h.requests) == 4  # emergencies are never blocked
    assert h.free_requests_left(3) == 0


def test_pro_plan_has_no_request_limit(app, client):
    h = hospital(client, pro=True)
    for _ in range(6):
        request_blood(client)
    assert len(h.requests) == 6 and h.free_requests_left(3) is None


def test_cancelled_requests_do_not_count(app, client):
    h = hospital(client)
    for _ in range(3):
        request_blood(client)
    client.post(f"/hospital/requests/{h.requests[0].id}/cancel")
    assert h.free_requests_left(3) == 1


def test_map_and_export_are_pro_features(app, client):
    hospital(client)
    r = client.get("/map")
    assert r.status_code == 402 and b"Pro feature" in r.data
    assert client.get("/hospital/requests/export.csv").status_code == 402
    h = Hospital.query.one()
    h.plan, h.plan_until = "pro", date.today()
    db.session.commit()
    assert client.get("/map").status_code == 200
    r = client.get("/hospital/requests/export.csv")
    assert r.status_code == 200 and r.mimetype == "text/csv"


def test_admin_keeps_map_without_a_plan(app, client):
    as_admin(client)
    assert client.get("/map").status_code == 200


def test_expired_pro_falls_back_to_free(app, client):
    h = hospital(client)
    h.plan, h.plan_until = "pro", date.today() - timedelta(days=1)
    db.session.commit()
    assert not h.is_pro and client.get("/map").status_code == 402


# ----------------------------------------------------------------- bank transfer (no online payments)
def test_bank_transfer_request_and_admin_confirmation(app, client):
    h = hospital(client)
    r = client.post("/hospital/billing/upgrade", data={"period": "monthly"}, follow_redirects=True)
    p = Payment.query.one()
    assert p.status == "Pending" and p.method == "transfer" and p.amount_ngn == 25000
    assert p.reference.encode() in r.data
    client.post("/hospital/billing/upgrade", data={"period": "monthly"})
    assert Payment.query.count() == 1  # no duplicate pending requests
    admin = User.query.filter_by(email="admin@test.io").one()
    assert Notification.query.filter_by(user_id=admin.id).filter(Notification.message.contains("bank transfer")).count() == 1

    as_admin(client)
    assert p.reference.encode() in client.get("/admin/payments").data
    client.post(f"/admin/payments/{p.id}/confirm")
    assert p.status == "Paid" and h.is_pro and h.plan_until == date.today() + timedelta(days=29)
    client.post(f"/admin/payments/{p.id}/confirm")  # confirming twice must not add more time
    assert h.plan_until == date.today() + timedelta(days=29)
    assert EmailLog.query.filter(EmailLog.subject.contains("Pro plan is active")).count() == 1


def test_paying_again_extends_after_current_period(app, client):
    h = hospital(client)
    for period in ("monthly", "yearly"):
        billing.activate(billing.new_payment(h, period, "manual"))
    assert h.plan_until == date.today() + timedelta(days=30 + 365 - 1)


def test_admin_sets_and_removes_plan_by_hand(app, client):
    h = hospital(client)
    as_admin(client)
    client.post(f"/admin/hospitals/{h.id}/plan", data={"action": "yearly"})
    assert h.is_pro and h.plan_until == date.today() + timedelta(days=364)
    client.post(f"/admin/hospitals/{h.id}/plan", data={"action": "free"})
    assert not h.is_pro and h.plan_until is None


def test_only_admins_manage_payments(app, client):
    hospital(client)
    assert client.get("/admin/payments").status_code == 403


# ----------------------------------------------------------------- Paystack (faked; no internet)
def test_paystack_checkout_and_verified_callback(app, client, monkeypatch):
    app.config["PAYSTACK_SECRET_KEY"] = "sk_test_fake"
    calls = []

    def fake(method, path, payload=None):
        calls.append((method, path, payload))
        if path == "/transaction/initialize":
            return {"status": True, "data": {"authorization_url": "https://checkout.paystack.com/abc"}}
        return {"status": True, "data": {"status": "success", "amount": 250000 * 100, "currency": "NGN"}}

    monkeypatch.setattr(billing, "_paystack", fake)
    h = hospital(client)
    r = client.post("/hospital/billing/upgrade", data={"period": "yearly"})
    assert r.status_code == 302 and r.headers["Location"] == "https://checkout.paystack.com/abc"
    p = Payment.query.one()
    assert calls[0][2]["amount"] == 250000 * 100 and calls[0][2]["reference"] == p.reference

    r = client.get(f"/hospital/billing/callback?reference={p.reference}", follow_redirects=True)
    assert b"Payment confirmed" in r.data and h.is_pro and p.status == "Paid"


def test_paystack_underpayment_is_rejected(app, client, monkeypatch):
    app.config["PAYSTACK_SECRET_KEY"] = "sk_test_fake"
    monkeypatch.setattr(billing, "_paystack", lambda m, path, payload=None: (
        {"status": True, "data": {"authorization_url": "https://x"}} if "initialize" in path
        else {"status": True, "data": {"status": "success", "amount": 100, "currency": "NGN"}}))
    h = hospital(client)
    client.post("/hospital/billing/upgrade", data={"period": "monthly"})
    p = Payment.query.one()
    r = client.get(f"/hospital/billing/callback?reference={p.reference}", follow_redirects=True)
    assert b"not completed" in r.data and not h.is_pro


def test_callback_cannot_use_another_hospitals_payment(app, client):
    hospital(client)
    other = Hospital(name="Other", registration_number="REG-9", phone="1", city="Lagos",
                     user=User(email="o@test.io", role="hospital", password_hash="x"))
    db.session.add(other)
    db.session.flush()
    p = billing.new_payment(other, "monthly", "paystack")
    db.session.commit()
    r = client.get(f"/hospital/billing/callback?reference={p.reference}", follow_redirects=True)
    assert b"could not find" in r.data and not other.is_pro


# ----------------------------------------------------------------- public pricing
def test_pricing_page_is_public_and_honest(client):
    page = client.get("/pricing").get_data(as_text=True)
    assert "25,000" in page and "250,000" in page
    assert "never blocked" in page and "Free for donors" in page and "never sold" in page
