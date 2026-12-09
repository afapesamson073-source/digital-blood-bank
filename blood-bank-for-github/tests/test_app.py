from datetime import date, timedelta

import pytest

from bloodbank import create_app
from bloodbank.models import (
    BloodInventory,
    BloodRequest,
    Donation,
    Donor,
    Hospital,
    User,
    db,
)
from config import TestConfig


@pytest.fixture
def app():
    from bloodbank import auth

    auth.FAILED_LOGINS.clear()
    app = create_app(TestConfig)
    with app.app_context():
        db.drop_all()
        db.create_all()
        from bloodbank import _ensure_defaults

        _ensure_defaults()  # main blood bank branch
        admin = User(email="admin@test.io", role="admin")
        admin.set_password("adminpass1")
        db.session.add(admin)
        db.session.commit()
        yield app
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, email, password):
    return client.post("/login", data={"email": email, "password": password}, follow_redirects=True)


def register_donor(client, email="d@test.io", group="O+", city="Lagos", consent=True):
    data = {
        "email": email, "password": "donorpass1", "confirm_password": "donorpass1",
        "full_name": "Test Donor", "blood_group": group, "phone": "08012345678",
        "city": city, "eligibility_ack": "on",
    }
    if consent:
        data["consent_to_contact"] = "on"
    return client.post("/register/donor", data=data, follow_redirects=True)


def register_hospital(client, email="h@test.io", reg="REG-1"):
    return client.post("/register/hospital", data={
        "email": email, "password": "hosppass1", "confirm_password": "hosppass1",
        "name": "Test Hospital", "registration_number": reg, "phone": "0809", "city": "Lagos",
    }, follow_redirects=True)


def add_stock(group, units, days_old=0):
    collected = date.today() - timedelta(days=days_old)
    db.session.add(BloodInventory(blood_group=group, units=units, collection_date=collected,
                                  expiry_date=collected + timedelta(days=42)))
    db.session.commit()


# ----------------------------------------------------------------- auth & roles
def test_password_is_hashed(app, client):
    register_donor(client)
    u = User.query.filter_by(email="d@test.io").one()
    assert u.password_hash != "donorpass1" and u.check_password("donorpass1")


def test_duplicate_email_rejected(client):
    register_donor(client)
    client.get("/logout")
    r = register_donor(client)
    assert b"already exists" in r.data
    assert User.query.filter_by(email="d@test.io").count() == 1


def test_role_based_access(client):
    register_donor(client)
    assert client.get("/admin/").status_code == 403
    assert client.get("/hospital/").status_code == 403
    assert client.get("/donor/").status_code == 200
    client.get("/logout")
    assert client.get("/admin/").status_code == 302  # redirect to login


def test_deactivated_user_cannot_login(app, client):
    register_donor(client)
    client.get("/logout")
    u = User.query.filter_by(email="d@test.io").one()
    u.is_active_account = False
    db.session.commit()
    r = login(client, "d@test.io", "donorpass1")
    assert b"deactivated" in r.data


def test_open_redirect_blocked(client):
    register_donor(client)
    client.get("/logout")
    r = client.post("/login?next=https://evil.example", data={"email": "d@test.io", "password": "donorpass1"})
    assert "evil.example" not in r.headers["Location"]


# ----------------------------------------------------------------- donor
def test_donor_toggle_availability(client):
    register_donor(client)
    client.post("/donor/availability")
    assert Donor.query.one().is_available is False


def test_underage_donor_rejected(client):
    r = client.post("/register/donor", data={
        "email": "kid@test.io", "password": "donorpass1", "confirm_password": "donorpass1",
        "full_name": "Kid", "blood_group": "A+", "phone": "1", "city": "X", "eligibility_ack": "on",
        "date_of_birth": (date.today() - timedelta(days=365 * 15)).isoformat(),
    }, follow_redirects=True)
    assert b"between 18 and 65" in r.data
    assert Donor.query.count() == 0


# ----------------------------------------------------------------- hospital
def test_unverified_hospital_cannot_search_or_request(client):
    register_hospital(client)
    r = client.get("/hospital/donors?blood_group=O%2B", follow_redirects=True)
    assert b"awaiting verification" in r.data
    client.post("/hospital/requests/new", data={"blood_group": "O+", "units": 2, "urgency": "Routine"})
    assert BloodRequest.query.count() == 0


def _verified_hospital_client(client):
    register_hospital(client)
    Hospital.query.one().is_verified = True
    db.session.commit()


def test_donor_search_privacy_and_compatibility(app, client):
    register_donor(client, "a@test.io", "O-", consent=True)
    client.get("/logout")
    register_donor(client, "b@test.io", "A+", consent=False)
    client.get("/logout")
    Donor.query.filter_by(blood_group="A+").one().phone = "08099999123"
    db.session.commit()
    _verified_hospital_client(client)

    r = client.get("/hospital/donors?blood_group=A%2B&city=lag&available=1")
    assert b"08099999123" not in r.data  # no consent: phone masked
    assert b"*123" in r.data
    assert b"08012345678" not in r.data  # O- donor not included without compatibility flag

    r = client.get("/hospital/donors?blood_group=A%2B&compatible=1&available=1")
    assert b"08012345678" in r.data  # O- donor with consent: phone shown


def test_recently_donated_donor_hidden_from_available_search(app, client):
    register_donor(client)
    client.get("/logout")
    d = Donor.query.one()
    db.session.add(Donation(donor=d, donation_date=date.today() - timedelta(days=10)))
    db.session.commit()
    _verified_hospital_client(client)
    assert b"Test Donor" not in client.get("/hospital/donors?blood_group=O%2B&available=1").data
    assert b"Test Donor" in client.get("/hospital/donors?blood_group=O%2B&available=0").data


def test_hospital_request_lifecycle(app, client):
    _verified_hospital_client(client)
    client.post("/hospital/requests/new", data={"blood_group": "B+", "units": 3, "urgency": "Urgent"})
    req = BloodRequest.query.one()
    assert req.status == "Pending"

    client.post(f"/hospital/requests/{req.id}/cancel")
    assert db.session.get(BloodRequest, req.id).status == "Cancelled"


def test_hospital_cannot_cancel_other_hospitals_request(app, client):
    _verified_hospital_client(client)
    client.post("/hospital/requests/new", data={"blood_group": "B+", "units": 1, "urgency": "Routine"})
    client.get("/logout")
    register_hospital(client, "h2@test.io", "REG-2")
    req = BloodRequest.query.one()
    assert client.post(f"/hospital/requests/{req.id}/cancel").status_code == 403
    assert db.session.get(BloodRequest, req.id).status == "Pending"


# ----------------------------------------------------------------- admin
def test_admin_approve_deducts_stock_fifo(app, client):
    add_stock("A+", 2, days_old=30)  # expires sooner
    add_stock("A+", 5, days_old=1)
    add_stock("A+", 9, days_old=60)  # already expired: must not be used
    _verified_hospital_client(client)
    client.post("/hospital/requests/new", data={"blood_group": "A+", "units": 4, "urgency": "Routine"})
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")

    req = BloodRequest.query.one()
    client.post(f"/admin/requests/{req.id}/approve", data={"admin_note": "OK"})
    assert db.session.get(BloodRequest, req.id).status == "Approved"
    batches = BloodInventory.query.order_by(BloodInventory.id).all()
    assert [b.units for b in batches] == [0, 3, 9]
    assert BloodInventory.units_available("A+") == 3

    client.post(f"/admin/requests/{req.id}/fulfil")
    assert db.session.get(BloodRequest, req.id).status == "Fulfilled"


def test_admin_cannot_approve_without_stock(app, client):
    add_stock("AB-", 1)
    _verified_hospital_client(client)
    client.post("/hospital/requests/new", data={"blood_group": "AB-", "units": 2, "urgency": "Emergency"})
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")
    req = BloodRequest.query.one()
    r = client.post(f"/admin/requests/{req.id}/approve", follow_redirects=True)
    assert b"Cannot approve" in r.data
    assert db.session.get(BloodRequest, req.id).status == "Pending"
    assert BloodInventory.units_available("AB-") == 1


def test_record_donation_adds_inventory_and_enforces_interval(app, client):
    register_donor(client, group="B-")
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")
    donor = Donor.query.one()

    client.post("/admin/donations", data={"donor_id": donor.id, "units": 1, "add_to_inventory": "1"})
    assert Donation.query.count() == 1
    assert BloodInventory.units_available("B-") == 1

    r = client.post("/admin/donations", data={"donor_id": donor.id, "units": 1}, follow_redirects=True)
    assert b"not eligible" in r.data
    assert Donation.query.count() == 1


def test_verify_hospital_and_reports(app, client):
    register_hospital(client)
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")
    h = Hospital.query.one()
    client.post(f"/admin/hospitals/{h.id}/verify")
    assert db.session.get(Hospital, h.id).is_verified

    assert client.get("/admin/reports").status_code == 200
    for kind in ["donors", "requests", "donations", "inventory"]:
        r = client.get(f"/admin/reports/export/{kind}.csv")
        assert r.status_code == 200 and r.mimetype == "text/csv"


def test_csrf_enforced_when_enabled():
    class CsrfConfig(TestConfig):
        WTF_CSRF_ENABLED = True

    app = create_app(CsrfConfig)
    with app.app_context():
        db.create_all()
        r = app.test_client().post("/login", data={"email": "x@y.z", "password": "p"})
        assert r.status_code == 400


def test_seed_data_and_all_pages_render(app, client):
    from bloodbank.seed import DEMO_PASSWORD, seed

    seed()
    pages = {
        "admin@bloodbank.local": ["/admin/", "/admin/donors", "/admin/donors/1", "/admin/hospitals", "/admin/inventory",
                                  "/admin/inventory?show=all", "/admin/inventory?show=expired", "/admin/requests",
                                  "/admin/requests?status=Pending", "/admin/donations", "/admin/reports"],
        "hospital1@bloodbank.local": ["/hospital/", "/hospital/donors?blood_group=O%2B&compatible=1",
                                      "/hospital/inventory?blood_group=AB%2B", "/hospital/requests",
                                      "/hospital/requests/new"],
        "hospital4@bloodbank.local": ["/hospital/", "/hospital/inventory"],
        "donor1@bloodbank.local": ["/donor/", "/donor/profile", "/donor/history", "/account/password"],
    }
    assert client.get("/").status_code == 200
    for email, urls in pages.items():
        login(client, email, DEMO_PASSWORD)
        for url in urls:
            assert client.get(url).status_code == 200, (email, url)
        client.get("/logout")
