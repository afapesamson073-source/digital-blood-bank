"""Tests for email alerts, map/distance, components, branches/transfers, QR tracing, charts and monthly report."""
from datetime import date, timedelta

from bloodbank.models import (
    BloodBank,
    BloodInventory,
    BloodRequest,
    Donor,
    EmailLog,
    Hospital,
    Issue,
    Transfer,
    User,
    compatible_groups,
    db,
    distance_km,
)
from test_app import app, client, login, register_donor, register_hospital  # noqa: F401


def stock(group, units, component="Whole Blood", bank=None, days_old=0):
    collected = date.today() - timedelta(days=days_old)
    from bloodbank.models import COMPONENTS
    b = BloodInventory(blood_group=group, component=component, units=units, collection_date=collected,
                       expiry_date=collected + timedelta(days=COMPONENTS[component]), bank=bank or BloodBank.main())
    db.session.add(b)
    db.session.commit()
    return b


def verified_hospital(client, city="Lagos"):
    register_hospital(client)
    h = Hospital.query.one()
    h.is_verified, h.city = True, city
    db.session.commit()
    return h


def as_admin(client):
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")


# ----------------------------------------------------------------- 1. email alerts
def test_emails_recorded_when_not_configured(app, client):
    stock("O+", 5)
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "O+", "units": 1, "urgency": "Routine"})
    as_admin(client)
    req = BloodRequest.query.one()
    client.post(f"/admin/requests/{req.id}/approve")
    mail = EmailLog.query.filter(EmailLog.subject.contains("approved")).one()
    assert mail.to_address == "h@test.io" and mail.status.startswith("Not sent")
    assert "/hospital/requests" in mail.body
    assert b"approved" in client.get("/admin/emails").data


def test_donor_can_turn_off_email_alerts(app, client):
    register_donor(client)
    client.post("/donor/profile", data={"full_name": "Test Donor", "phone": "1", "city": "Lagos",
                                        "is_available": "on"})  # email_alerts unticked
    assert Donor.query.one().email_alerts is False
    as_admin(client)
    client.post("/admin/appeals", data={"blood_group": "O+", "units_needed": 1, "city": "Lagos"})
    assert EmailLog.query.count() == 0  # notified in-app but not emailed


def test_emergency_request_emails_admin(app, client):
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "AB-", "units": 2, "urgency": "Emergency"})
    assert EmailLog.query.filter_by(to_address="admin@test.io").count() == 1


# ----------------------------------------------------------------- 2. map & distance
def test_distance_and_nearest_first(app, client):
    assert distance_km((6.5244, 3.3792), (7.3775, 3.9470)) in range(110, 125)  # Lagos -> Ibadan
    register_donor(client, "far@test.io", "O+", city="Kano")
    client.get("/logout")
    register_donor(client, "near@test.io", "O+", city="Ikeja")
    client.get("/logout")
    User.query.filter_by(email="far@test.io").one().donor.phone = "08000000111"
    User.query.filter_by(email="near@test.io").one().donor.phone = "08000000999"
    db.session.commit()
    verified_hospital(client, city="Lagos")
    page = client.get("/hospital/donors?blood_group=O%2B&available=1&sort=distance").get_data(as_text=True)
    near_pos = page.find(User.query.filter_by(email="near@test.io").one().donor.phone[-3:])
    far_pos = page.find(User.query.filter_by(email="far@test.io").one().donor.phone[-3:])
    assert 0 < near_pos < far_pos
    assert "km" in page


def test_map_shows_counts_not_names(app, client):
    register_donor(client, "m@test.io", "A+", city="Lagos")
    client.get("/logout")
    h = verified_hospital(client)
    h.plan = "pro"  # the donor map is a Pro feature for hospitals
    db.session.commit()
    page = client.get("/map?blood_group=A%2B").get_data(as_text=True)
    assert '"name": "Lagos"' in page and '"total": 1' in page
    assert "Test Donor" not in page and "08012345678" not in page


def test_donor_cannot_open_map(app, client):
    register_donor(client)
    assert client.get("/map").status_code == 403


# ----------------------------------------------------------------- 3. components
def test_plasma_compatibility_is_reversed():
    assert compatible_groups("O+", "Plasma") == ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
    assert compatible_groups("AB-", "Plasma") == ["AB+", "AB-"]
    assert compatible_groups("AB-", "Red Cells") == ["AB-", "A-", "B-", "O-"]


def test_request_uses_matching_component_stock(app, client):
    stock("A+", 5, "Whole Blood")
    stock("A+", 1, "Plasma")
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "A+", "component": "Plasma", "units": 2,
                                                "urgency": "Urgent"})
    as_admin(client)
    req = BloodRequest.query.one()
    assert req.component == "Plasma"
    r = client.post(f"/admin/requests/{req.id}/approve", follow_redirects=True)
    assert b"Cannot approve" in r.data  # whole blood must not be used for a plasma request
    assert BloodInventory.units_available("A+", "Whole Blood") == 5


def test_component_shelf_life_used_for_new_stock(app, client):
    as_admin(client)
    client.post("/admin/inventory", data={"blood_group": "B+", "component": "Platelets", "units": 2})
    b = BloodInventory.query.filter_by(component="Platelets").one()
    assert (b.expiry_date - b.collection_date).days == 5


# ----------------------------------------------------------------- 4. branches & transfers
def test_transfer_moves_stock_and_keeps_history(app, client):
    main = BloodBank.main()
    other = BloodBank(name="Ibadan Centre", city="Ibadan")
    db.session.add(other)
    db.session.commit()
    original = stock("O-", 4, bank=main)
    as_admin(client)
    client.post("/admin/transfers", data={"from_bank_id": main.id, "to_bank_id": other.id, "blood_group": "O-",
                                          "component": "Whole Blood", "units": 3})
    assert BloodInventory.units_available("O-", bank_id=main.id) == 1
    assert BloodInventory.units_available("O-", bank_id=other.id) == 3
    moved = BloodInventory.query.filter_by(bank_id=other.id).one()
    assert moved.parent_id == original.id and moved.expiry_date == original.expiry_date
    assert Transfer.query.count() == 1


def test_transfer_refused_when_not_enough(app, client):
    other = BloodBank(name="Abuja Centre", city="Abuja")
    db.session.add(other)
    db.session.commit()
    stock("AB+", 1)
    as_admin(client)
    r = client.post("/admin/transfers", data={"from_bank_id": BloodBank.main().id, "to_bank_id": other.id,
                                              "blood_group": "AB+", "component": "Whole Blood", "units": 5},
                    follow_redirects=True)
    assert b"only has 1" in r.data and Transfer.query.count() == 0


def test_add_branch(app, client):
    as_admin(client)
    client.post("/admin/banks", data={"name": "Port Harcourt Centre", "city": "Port Harcourt"})
    assert BloodBank.query.filter_by(name="Port Harcourt Centre").one().coords is not None


# ----------------------------------------------------------------- 5. QR labels & tracing
def test_label_has_qr_and_trace_shows_journey(app, client):
    register_donor(client, group="B+")
    donor = Donor.query.one()
    as_admin(client)
    client.post("/admin/donations", data={"donor_id": donor.id, "units": 1, "add_to_inventory": "1"})
    bag = BloodInventory.query.one()
    label = client.get(f"/admin/inventory/{bag.id}/label").get_data(as_text=True)
    assert "<svg" in label and bag.code in label

    client.get("/logout")
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "B+", "units": 1, "urgency": "Routine",
                                                "patient_reference": "PT-555"})
    as_admin(client)
    req = BloodRequest.query.one()
    client.post(f"/admin/requests/{req.id}/approve")
    assert Issue.query.one().batch_id == bag.id
    page = client.get(f"/admin/trace?code={bag.code}").get_data(as_text=True)
    assert "Test Donor" in page and "Test Hospital" in page and "PT-555" in page


def test_trace_follows_transfers(app, client):
    other = BloodBank(name="Ibadan Centre", city="Ibadan")
    db.session.add(other)
    db.session.commit()
    original = stock("A-", 2)
    as_admin(client)
    client.post("/admin/transfers", data={"from_bank_id": BloodBank.main().id, "to_bank_id": other.id,
                                          "blood_group": "A-", "component": "Whole Blood", "units": 2})
    moved = BloodInventory.query.filter_by(bank_id=other.id).one()
    page = client.get(f"/admin/trace?code={moved.code}").get_data(as_text=True)
    assert original.code in page and "Transferred" in page


def test_trace_unknown_code(app, client):
    as_admin(client)
    assert b"No bag found" in client.get("/admin/trace?code=DBB-999999", follow_redirects=True).data


def test_hospital_cannot_trace(app, client):
    verified_hospital(client)
    assert client.get("/admin/trace?code=DBB-000001").status_code == 403


# ----------------------------------------------------------------- 6. charts & monthly report
def test_reports_page_has_charts_and_table_view(app, client):
    as_admin(client)
    page = client.get("/admin/reports").get_data(as_text=True)
    assert 'id="monthlyChart"' in page and "chart.umd.js" in page and "Show as table" in page


def test_monthly_report(app, client):
    register_donor(client, group="O-")
    donor = Donor.query.one()
    as_admin(client)
    last_month = (date.today().replace(day=1) - timedelta(days=1)).replace(day=5)
    client.post("/admin/donations", data={"donor_id": donor.id, "units": 1, "donation_date": last_month.isoformat(),
                                          "add_to_inventory": "0"})
    page = client.get(f"/admin/reports/monthly?month={last_month:%Y-%m}").get_data(as_text=True)
    assert f"Monthly report: {last_month:%B %Y}" in page and "Print / Save as PDF" in page
    assert ">1</div><div class=\"small text-body-secondary\">Donations" in page.replace("\n", "")


# ----------------------------------------------------------------- 7. deployment readiness
def test_wsgi_entry_point_and_env_file(tmp_path, monkeypatch):
    import importlib

    wsgi = importlib.import_module("wsgi")
    assert wsgi.application is not None


def test_auto_migrate_adds_missing_columns(tmp_path):
    """An older database without the new columns is upgraded on start-up."""
    import sqlite3

    from bloodbank import create_app
    from config import TestConfig

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE blood_inventory (id INTEGER PRIMARY KEY, blood_group VARCHAR(3) NOT NULL, "
                "units INTEGER NOT NULL, collection_date DATE NOT NULL, expiry_date DATE NOT NULL, "
                "source VARCHAR(120), donation_id INTEGER, updated_at DATETIME)")
    con.execute("INSERT INTO blood_inventory (blood_group, units, collection_date, expiry_date) "
                "VALUES ('O+', 3, '2026-12-01', '2027-01-12')")
    con.commit()
    con.close()

    class OldDb(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{path}"

    app = create_app(OldDb)
    with app.app_context():
        b = BloodInventory.query.one()
        assert b.component == "Whole Blood" and b.bank is not None
        db.session.remove()
        db.engine.dispose()
