"""Sample data for demonstrating the prototype. All people and hospitals are fictional."""

import random
from datetime import date, datetime, timedelta

from .models import (
    COMPONENTS,
    BloodBank,
    Transfer,
    APPOINTMENT_SLOTS,
    APPT_COMPLETED,
    APPT_NO_SHOW,
    BLOOD_GROUPS,
    DONATION_SITES,
    Appeal,
    AppealResponse,
    Appointment,
    AuditLog,
    Notification,
    REQ_APPROVED,
    REQ_FULFILLED,
    REQ_PENDING,
    REQ_REJECTED,
    ROLE_ADMIN,
    ROLE_DONOR,
    ROLE_HOSPITAL,
    BloodInventory,
    BloodRequest,
    Donation,
    Donor,
    Hospital,
    User,
    db,
    utcnow,
)

DEMO_PASSWORD = "password123"

FIRST = ["Ada", "Tunde", "Chioma", "Ibrahim", "Ngozi", "Femi", "Aisha", "Emeka", "Zainab", "Kunle",
         "Bisi", "Musa", "Amaka", "Segun", "Halima", "Obinna", "Yetunde", "Sani", "Ifeoma", "Dayo"]
LAST = ["Okafor", "Adeyemi", "Bello", "Eze", "Ogunleye", "Abubakar", "Nwosu", "Balogun", "Usman", "Okeke"]
CITIES = [("Lagos", "Lagos"), ("Ibadan", "Oyo"), ("Abuja", "FCT"), ("Enugu", "Enugu"), ("Kano", "Kano")]
# Rough population distribution of blood groups
GROUP_WEIGHTS = [22, 2, 20, 2, 4, 1, 45, 4]


def _user(email, role):
    u = User(email=email, role=role)
    u.set_password(DEMO_PASSWORD)
    return u


def seed(reset=True):
    rng = random.Random(42)
    if reset:
        db.drop_all()
        db.create_all()

    db.session.add(_user("admin@bloodbank.local", ROLE_ADMIN))

    banks = [
        BloodBank(name="Central Blood Bank", city="Lagos", address="1 Marina Road", phone="08010000001", is_main=True),
        BloodBank(name="Ibadan Regional Blood Centre", city="Ibadan", address="5 Ring Road", phone="08010000002"),
        BloodBank(name="Abuja Blood Centre", city="Abuja", address="12 Garki Way", phone="08010000003"),
    ]
    db.session.add_all(banks)

    hospitals = []
    for i, (name, city, verified) in enumerate([
        ("City General Hospital", "Lagos", True),
        ("St. Mary's Medical Centre", "Ibadan", True),
        ("Capital Teaching Hospital", "Abuja", True),
        ("Hope Specialist Clinic", "Enugu", False),
    ], start=1):
        u = _user(f"hospital{i}@bloodbank.local", ROLE_HOSPITAL)
        u.hospital = Hospital(
            name=name, registration_number=f"HOSP-{1000 + i}", phone=f"0801000{1000 + i}",
            address=f"{i} Hospital Road", city=city, state=dict(CITIES)[city], is_verified=verified,
        )
        hospitals.append(u.hospital)
        db.session.add(u)

    donors = []
    for i in range(40):
        city, state = rng.choice(CITIES)
        u = _user("donor1@bloodbank.local" if i == 0 else f"donor{i + 1}@bloodbank.local", ROLE_DONOR)
        u.donor = Donor(
            full_name=f"{rng.choice(FIRST)} {rng.choice(LAST)}",
            blood_group="O+" if i == 0 else rng.choices(BLOOD_GROUPS, GROUP_WEIGHTS)[0],
            gender=rng.choice(["Male", "Female"]),
            date_of_birth=date.today() - timedelta(days=365 * rng.randint(19, 58) + rng.randint(0, 364)),
            phone=f"080{rng.randint(10000000, 99999999)}",
            city="Lagos" if i == 0 else city,
            state="Lagos" if i == 0 else state,
            is_available=rng.random() > 0.2,
            consent_to_contact=rng.random() > 0.25,
        )
        donors.append(u.donor)
        db.session.add(u)
    db.session.flush()

    # Donation history spread over the last ~8 months; recent donations stock the inventory
    # donor1 (the demo donor) gets a fixed history: 3 past donations, eligible to donate again now
    for days_ago in (70, 170, 280):
        db.session.add(Donation(donor=donors[0], donation_date=date.today() - timedelta(days=days_ago), units=1,
                                location="Central Blood Bank"))
    for donor in donors[1:]:
        when = date.today() - timedelta(days=rng.randint(1, 60))
        for _ in range(rng.randint(0, 3)):
            d = Donation(donor=donor, donation_date=when, units=1, location="Central Blood Bank")
            db.session.add(d)
            if (date.today() - when).days < 42:
                db.session.add(BloodInventory(
                    blood_group=donor.blood_group, units=1, collection_date=when,
                    expiry_date=when + timedelta(days=42), source=f"Donation by {donor.full_name}", donation=d,
                    bank=banks[0],
                ))
            when -= timedelta(days=rng.randint(60, 110))

    # Bulk whole blood received from partner blood banks, spread over the branches
    for g, n in zip(BLOOD_GROUPS, [12, 3, 10, 2, 4, 1, 18, 5]):
        collected = date.today() - timedelta(days=rng.randint(3, 38))
        db.session.add(BloodInventory(blood_group=g, units=n, collection_date=collected, bank=banks[0],
                                      expiry_date=collected + timedelta(days=42), source="Regional transfer"))
    for bank, counts in ((banks[1], [5, 1, 4, 0, 2, 0, 8, 2]), (banks[2], [4, 0, 3, 1, 1, 0, 6, 1])):
        for g, n in zip(BLOOD_GROUPS, counts):
            if n:
                collected = date.today() - timedelta(days=rng.randint(3, 35))
                db.session.add(BloodInventory(blood_group=g, units=n, collection_date=collected, bank=bank,
                                              expiry_date=collected + timedelta(days=42), source="Regional transfer"))

    # Separated components: red cells, plasma (frozen, keeps a year) and platelets (keep 5 days)
    for component, counts, max_age in (("Red Cells", [6, 1, 5, 1, 2, 0, 9, 3], 30),
                                       ("Plasma", [8, 2, 6, 1, 3, 2, 10, 2], 200),
                                       ("Platelets", [2, 0, 2, 0, 1, 0, 3, 1], 3)):
        for g, n in zip(BLOOD_GROUPS, counts):
            if n:
                collected = date.today() - timedelta(days=rng.randint(0, max_age))
                db.session.add(BloodInventory(
                    blood_group=g, component=component, units=n, collection_date=collected,
                    expiry_date=collected + timedelta(days=COMPONENTS[component]),
                    bank=banks[0] if component != "Plasma" or g != "AB+" else banks[1], source="Component separation",
                ))

    # Requests in a variety of states
    statuses = [REQ_PENDING, REQ_PENDING, REQ_PENDING, REQ_APPROVED, REQ_FULFILLED, REQ_FULFILLED, REQ_REJECTED]
    for i in range(12):
        h = rng.choice(hospitals[:3])
        created = utcnow() - timedelta(days=rng.randint(0, 150), hours=rng.randint(0, 23))
        status = statuses[i % len(statuses)] if i < 10 else REQ_PENDING
        db.session.add(BloodRequest(
            hospital=h,
            blood_group=rng.choices(BLOOD_GROUPS, GROUP_WEIGHTS)[0],
            units=rng.randint(1, 4),
            urgency=rng.choice(["Routine", "Routine", "Urgent", "Emergency"]),
            patient_reference=f"PT-{rng.randint(10000, 99999)}",
            reason=rng.choice(["Surgery", "Trauma", "Anaemia", "Childbirth complication", "Cancer treatment"]),
            status=status,
            admin_note="Insufficient stock at the time" if status == REQ_REJECTED else None,
            created_at=created,
            updated_at=created + timedelta(hours=rng.randint(1, 12)) if status != REQ_PENDING else created,
        ))

    db.session.flush()
    # Approved and fulfilled requests take real bags from stock, so they can be traced
    for req in BloodRequest.query.filter(BloodRequest.status.in_([REQ_APPROVED, REQ_FULFILLED])):
        try:
            BloodInventory.deduct(req.blood_group, req.units, req.component, request=req)
            for issue in req.issues:
                issue.created_at = req.updated_at
        except ValueError:
            pass

    # Component requests
    for component, group, units, urgency in (("Plasma", "A+", 2, "Urgent"), ("Platelets", "O+", 1, "Emergency")):
        db.session.add(BloodRequest(hospital=hospitals[1], blood_group=group, component=component, units=units,
                                    urgency=urgency, patient_reference=f"PT-{rng.randint(10000, 99999)}",
                                    reason="Cancer treatment" if component == "Platelets" else "Bleeding disorder",
                                    status=REQ_PENDING, created_at=utcnow() - timedelta(hours=rng.randint(3, 20))))

    # An emergency request that stock cannot cover, to demonstrate appeals
    short = BloodRequest(hospital=hospitals[0], blood_group="AB-", units=6, urgency="Emergency",
                         patient_reference="PT-77120", reason="Trauma", status=REQ_PENDING,
                         created_at=utcnow() - timedelta(hours=2), updated_at=utcnow() - timedelta(hours=2))
    db.session.add(short)
    db.session.flush()

    _seed_new_features(rng, donors, hospitals, short)
    _seed_plans(hospitals)
    db.session.commit()


def _seed_plans(hospitals):
    """Hospital 1 and 2 pay for Pro; hospital 3 is on Free with a bank transfer waiting for the admin."""
    from .models import Payment

    today = date.today()
    for h, period, amount, paid_days_ago in [(hospitals[0], "yearly", 250000, 40), (hospitals[1], "monthly", 25000, 10)]:
        days = 365 if period == "yearly" else 30
        h.plan, h.plan_until = "pro", today - timedelta(days=paid_days_ago) + timedelta(days=days - 1)
        db.session.add(Payment(hospital=h, reference=f"DBB-{h.id or 0}-seed{period[0]}", period=period, amount_ngn=amount,
                               method="paystack", status="Paid",
                               created_at=utcnow() - timedelta(days=paid_days_ago),
                               paid_at=utcnow() - timedelta(days=paid_days_ago)))
    db.session.add(Payment(hospital=hospitals[2], reference="DBB-3-seedtransfer", period="monthly", amount_ngn=25000,
                           method="transfer", status="Pending", created_at=utcnow() - timedelta(hours=3)))


def _seed_new_features(rng, donors, hospitals, short_request):
    """Appointments, an open appeal, notifications and audit entries."""
    admin = User.query.filter_by(role=ROLE_ADMIN).first()
    others = donors[1:]
    eligible = [d for d in others if d.is_eligible and d.is_available]
    rng.shuffle(eligible)
    today = date.today()

    # Appointments: today, upcoming, and closed ones in the past
    slots = iter(APPOINTMENT_SLOTS * 5)
    for d in eligible[:3]:
        db.session.add(Appointment(donor=d, date=today, time_slot=next(slots), site=DONATION_SITES[0]))
    for i, d in enumerate(eligible[3:7], start=1):
        day = today + timedelta(days=i + 1)
        if day.weekday() == 6:
            day += timedelta(days=1)
        db.session.add(Appointment(donor=d, date=day, time_slot=rng.choice(APPOINTMENT_SLOTS),
                                   site=rng.choice(DONATION_SITES)))
    if len(eligible) > 7:
        db.session.add(Appointment(donor=eligible[7], date=today - timedelta(days=1), time_slot="10:00",
                                   site=DONATION_SITES[0]))  # not yet closed
    past_donations = [dn for d in others for dn in d.donations][:4]
    for dn in past_donations:
        db.session.add(Appointment(donor=dn.donor, date=dn.donation_date, time_slot="11:00",
                                   site=DONATION_SITES[0], status=APPT_COMPLETED, donation=dn))
    if len(others) > 10:
        db.session.add(Appointment(donor=others[10], date=today - timedelta(days=9), time_slot="15:00",
                                   site=DONATION_SITES[1], status=APPT_NO_SHOW))
    db.session.add(Appointment(donor=donors[0], date=today - timedelta(days=70), time_slot="09:00",
                               site=DONATION_SITES[0], status=APPT_COMPLETED, donation=donors[0].donations[0]))

    # An open appeal for A+ in Lagos (donor1 is O+ in Lagos, so it shows on their dashboard)
    appeal = Appeal(blood_group="A+", city="Lagos", units_needed=3,
                    message="Needed for a mother after a difficult childbirth at City General Hospital.",
                    created_at=utcnow() - timedelta(hours=5))
    db.session.add(appeal)
    db.session.flush()
    targets = [d for d in appeal.matching_donors_query().all() if d.is_eligible]
    appeal.donors_notified = len(targets)
    for d in targets:
        db.session.add(Notification(user=d.user, level="danger", link="/donor/",
                                    message="Urgent appeal: a patient with blood group A+ needs blood in Lagos, and your blood group can help.",
                                    created_at=utcnow() - timedelta(hours=5)))
    for d in [t for t in targets if t is not donors[0]][:2]:
        db.session.add(AppealResponse(appeal=appeal, donor=d, response="Yes",
                                      created_at=utcnow() - timedelta(hours=rng.randint(1, 4))))

    # Notifications for the demo accounts
    def note(user, msg, link, level="info", hours=1):
        db.session.add(Notification(user=user, message=msg, link=link, level=level,
                                    created_at=utcnow() - timedelta(hours=hours)))

    note(admin, f"Emergency request #{short_request.id} from {hospitals[0].name}: 6 unit(s) of AB- "
                "(not enough in stock).", "/admin/requests?status=Pending", "danger", 2)
    note(admin, f"New hospital registered: {hospitals[3].name} is awaiting verification.", "/admin/hospitals",
         "warning", 30)
    note(admin, "Low stock: only 1 unit(s) of AB- left.", "/admin/inventory", "warning", 26)
    note(hospitals[0].user, "Your hospital has been verified. You can now search donors and request blood.",
         "/hospital/", "success", 200)
    note(hospitals[0].user, "Request approved: 2 unit(s) of O+ reserved for you.", "/hospital/requests", "success", 20)
    note(donors[0].user, f"Thank you for donating on {donors[0].donations[0].donation_date:%d %b %Y}! "
                         "Your certificate is ready.", f"/donor/donations/{donors[0].donations[0].id}/certificate",
         "success", 24 * 70)

    # One earlier transfer between branches (keeps the bag history linked)
    banks = BloodBank.query.order_by(BloodBank.id).all()
    for batch, take in BloodInventory.deduct("O+", 3, "Whole Blood", bank_id=banks[0].id):
        db.session.add(BloodInventory(blood_group="O+", component="Whole Blood", units=take,
                                      collection_date=batch.collection_date, expiry_date=batch.expiry_date,
                                      source=f"Transfer from {banks[0].name}", bank=banks[2], parent=batch))
    db.session.add(Transfer(from_bank=banks[0], to_bank=banks[2], blood_group="O+", component="Whole Blood", units=3,
                            note="Road accident cases in Abuja", created_at=utcnow() - timedelta(days=2)))

    # A few audit entries
    for user, action, details, hours in [
        (admin, "login", "", 3),
        (hospitals[0].user, "login", "", 2),
        (hospitals[0].user, "donor_search", "group=A+ +compatible city=Lagos: 6 result(s), 4 phone number(s) shown", 2),
        (None, "login_failed", "email=unknown@example.com", 1),
        (admin, "appeal_sent", f"#{appeal.id} A+ in Lagos: {len(targets)} donor(s) notified", 5),
    ]:
        db.session.add(AuditLog(user=user, action=action, details=details, ip_address="127.0.0.1",
                                created_at=utcnow() - timedelta(hours=hours)))
