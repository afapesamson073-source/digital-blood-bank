"""Tests for notifications, appointments, appeals, audit log, password reset, lockout and public pages."""
from datetime import date, timedelta

from bloodbank.models import (
    Appeal,
    AppealResponse,
    Appointment,
    AuditLog,
    BloodInventory,
    BloodRequest,
    Donation,
    Donor,
    Hospital,
    Notification,
    User,
    db,
)
from test_app import add_stock, app, client, login, register_donor, register_hospital  # noqa: F401


def next_weekday(days_ahead=2):
    d = date.today() + timedelta(days=days_ahead)
    return d + timedelta(days=1) if d.weekday() == 6 else d


def verified_hospital(client):
    register_hospital(client)
    Hospital.query.one().is_verified = True
    db.session.commit()


def as_admin(client):
    client.get("/logout")
    login(client, "admin@test.io", "adminpass1")


# ----------------------------------------------------------------- notifications
def test_request_notifies_admin_and_approval_notifies_hospital(app, client):
    add_stock("O+", 5)
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "O+", "units": 2, "urgency": "Emergency"})
    admin = User.query.filter_by(role="admin").one()
    assert Notification.query.filter_by(user_id=admin.id).filter(Notification.message.contains("Emergency")).count() == 1

    as_admin(client)
    assert b"bi-bell-fill" in client.get("/admin/").data  # unread bell shown
    req = BloodRequest.query.one()
    client.post(f"/admin/requests/{req.id}/approve")
    hosp_user = Hospital.query.one().user
    assert Notification.query.filter_by(user_id=hosp_user.id).filter(Notification.message.contains("approved")).count() == 1


def test_notification_page_marks_read_and_is_private(app, client):
    register_donor(client)
    me = User.query.filter_by(email="d@test.io").one()
    admin = User.query.filter_by(role="admin").one()
    Notification.send(me, "Hello donor", "/donor/")
    Notification.send(admin, "Admin only", "/admin/")
    db.session.commit()
    r = client.get("/notifications")
    assert b"Hello donor" in r.data and b"Admin only" not in r.data
    assert Notification.query.filter_by(user_id=me.id, is_read=False).count() == 0
    other = Notification.query.filter_by(user_id=admin.id).one()
    assert client.get(f"/notifications/{other.id}").status_code == 403


# ----------------------------------------------------------------- appointments
def test_donor_books_and_slot_capacity_enforced(app, client):
    day = next_weekday()
    for i in range(3):  # fill the slot with three other donors
        register_donor(client, f"o{i}@test.io")
        client.post("/donor/appointments", data={"date": day.isoformat(), "time_slot": "10:00", "site": "Central Blood Bank"})
        client.get("/logout")
    assert Appointment.query.count() == 3
    register_donor(client, "late@test.io")
    r = client.post("/donor/appointments", data={"date": day.isoformat(), "time_slot": "10:00",
                                                 "site": "Central Blood Bank"}, follow_redirects=True)
    assert b"slot is full" in r.data
    assert Appointment.query.count() == 3


def test_cannot_book_before_eligible_or_twice(app, client):
    register_donor(client)
    donor = Donor.query.one()
    db.session.add(Donation(donor=donor, donation_date=date.today() - timedelta(days=10)))
    db.session.commit()
    r = client.post("/donor/appointments", data={"date": next_weekday().isoformat(), "time_slot": "09:00",
                                                 "site": "Central Blood Bank"}, follow_redirects=True)
    assert b"earliest date" in r.data and Appointment.query.count() == 0

    ok_day = next_weekday(50)
    client.post("/donor/appointments", data={"date": ok_day.isoformat(), "time_slot": "09:00", "site": "Central Blood Bank"})
    assert Appointment.query.count() == 1
    r = client.post("/donor/appointments", data={"date": ok_day.isoformat(), "time_slot": "11:00",
                                                 "site": "Central Blood Bank"}, follow_redirects=True)
    assert b"already have an upcoming appointment" in r.data and Appointment.query.count() == 1


def test_admin_completes_appointment_records_donation_and_stock(app, client):
    register_donor(client, group="B-")
    donor = Donor.query.one()
    appt = Appointment(donor=donor, date=date.today(), time_slot="09:00", site="Central Blood Bank")
    db.session.add(appt)
    db.session.commit()
    as_admin(client)
    client.post(f"/admin/appointments/{appt.id}/complete", data={"units": "1", "passed_screening": "1"})
    appt = db.session.get(Appointment, appt.id)
    assert appt.status == "Completed" and appt.donation is not None
    assert BloodInventory.units_available("B-") == 1
    assert Notification.query.filter_by(user_id=donor.user.id).filter(Notification.message.contains("Thank you")).count() == 1


def test_failed_screening_not_added_to_stock(app, client):
    register_donor(client, group="A-")
    appt = Appointment(donor=Donor.query.one(), date=date.today(), time_slot="09:00", site="Central Blood Bank")
    db.session.add(appt)
    db.session.commit()
    as_admin(client)
    client.post(f"/admin/appointments/{appt.id}/complete", data={"units": "1", "passed_screening": "0"})
    assert Donation.query.count() == 1 and BloodInventory.units_available("A-") == 0


# ----------------------------------------------------------------- appeals
def test_appeal_targets_only_compatible_donors_and_response_flow(app, client):
    register_donor(client, "oneg@test.io", "O-", city="Lagos")     # compatible with AB-
    client.get("/logout")
    register_donor(client, "apos@test.io", "A+", city="Lagos")     # NOT compatible with AB-
    client.get("/logout")
    register_donor(client, "aneg@test.io", "A-", city="Kano")      # compatible but wrong city
    as_admin(client)
    client.post("/admin/appeals", data={"blood_group": "AB-", "units_needed": 2, "city": "Lagos"})
    appeal = Appeal.query.one()
    assert appeal.donors_notified == 1
    notified = {n.user.email for n in Notification.query.filter(Notification.message.contains("Urgent appeal"))}
    assert notified == {"oneg@test.io"}

    client.get("/logout")
    login(client, "oneg@test.io", "donorpass1")
    assert b"Urgent appeal" in client.get("/donor/").data
    r = client.post(f"/donor/appeals/{appeal.id}/respond", data={"response": "Yes"})
    assert "/donor/appointments" in r.headers["Location"]
    assert AppealResponse.query.one().response == "Yes"

    client.get("/logout")
    login(client, "apos@test.io", "donorpass1")
    assert b"Urgent appeal" not in client.get("/donor/").data
    client.post(f"/donor/appeals/{appeal.id}/respond", data={"response": "Yes"})
    assert AppealResponse.query.count() == 1  # incompatible donor cannot respond


def test_appeal_prefilled_from_short_request(app, client):
    add_stock("AB-", 1)
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "AB-", "units": 4, "urgency": "Emergency"})
    as_admin(client)
    req = BloodRequest.query.one()
    page = client.get(f"/admin/appeals?request_id={req.id}").data
    assert b'value="3"' in page  # shortfall of 3 units pre-filled


# ----------------------------------------------------------------- audit & security
def test_donor_search_is_audited(app, client):
    verified_hospital(client)
    client.get("/hospital/donors?blood_group=O%2B&available=0")
    entry = AuditLog.query.filter_by(action="donor_search").one()
    assert entry.user.role == "hospital" and "group=O+" in entry.details
    as_admin(client)
    assert b"donor search" in client.get("/admin/audit").data


def test_login_lockout_after_five_failures(app, client):
    register_donor(client)
    client.get("/logout")
    for _ in range(5):
        client.post("/login", data={"email": "d@test.io", "password": "wrong-password"})
    r = client.post("/login", data={"email": "d@test.io", "password": "donorpass1"})
    assert r.status_code == 429 and b"Too many failed attempts" in r.data
    assert AuditLog.query.filter_by(action="login_failed").count() == 5


def test_admin_password_reset(app, client):
    register_donor(client)
    user = User.query.filter_by(email="d@test.io").one()
    as_admin(client)
    r = client.post(f"/admin/users/{user.id}/reset-password", follow_redirects=True)
    text = r.get_data(as_text=True)
    temp = text.split("Temporary password for d@test.io: ")[1].split(".")[0]
    client.get("/logout")
    assert b"Welcome" in login(client, "d@test.io", temp).data
    assert not db.session.get(User, user.id).check_password("donorpass1")


def test_certificate_only_for_own_donation(app, client):
    register_donor(client, "a@test.io")
    mine = Donation(donor=Donor.query.filter_by(user_id=User.query.filter_by(email="a@test.io").one().id).one(),
                    donation_date=date.today() - timedelta(days=5))
    db.session.add(mine)
    db.session.commit()
    assert b"Certificate of Blood Donation" in client.get(f"/donor/donations/{mine.id}/certificate").data
    client.get("/logout")
    register_donor(client, "b@test.io")
    assert client.get(f"/donor/donations/{mine.id}/certificate").status_code == 403


def test_required_by_in_past_rejected(app, client):
    verified_hospital(client)
    client.post("/hospital/requests/new", data={"blood_group": "O+", "units": 1, "urgency": "Routine",
                                                "required_by": (date.today() - timedelta(days=1)).isoformat()})
    assert BloodRequest.query.count() == 0


def test_public_pages(client):
    assert b"Can I donate blood?" in client.get("/eligibility").data
    page = client.get("/compatibility").data
    assert b"universal donor" in page and page.count(b"compat-yes") == 27  # 27 compatible pairs
