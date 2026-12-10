from datetime import date, datetime, timedelta, timezone

from flask import current_app
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]

# Recipient group -> donor groups whose red cells it can receive
COMPATIBLE_DONORS = {
    "O-": ["O-"],
    "O+": ["O+", "O-"],
    "A-": ["A-", "O-"],
    "A+": ["A+", "A-", "O+", "O-"],
    "B-": ["B-", "O-"],
    "B+": ["B+", "B-", "O+", "O-"],
    "AB-": ["AB-", "A-", "B-", "O-"],
    "AB+": BLOOD_GROUPS,
}

ROLE_DONOR, ROLE_HOSPITAL, ROLE_ADMIN = "donor", "hospital", "admin"

REQ_PENDING = "Pending"
REQ_APPROVED = "Approved"
REQ_REJECTED = "Rejected"
REQ_FULFILLED = "Fulfilled"
REQ_CANCELLED = "Cancelled"
REQUEST_STATUSES = [REQ_PENDING, REQ_APPROVED, REQ_REJECTED, REQ_FULFILLED, REQ_CANCELLED]
URGENCY_LEVELS = ["Routine", "Urgent", "Emergency"]

# Blood components and their shelf life in days
COMPONENTS = {
    "Whole Blood": 42,
    "Red Cells": 42,
    "Plasma": 365,  # frozen
    "Platelets": 5,
}
COMPONENT_NAMES = list(COMPONENTS)
DEFAULT_COMPONENT = "Whole Blood"
COMPONENT_HELP = {
    "Whole Blood": "Trauma and major blood loss",
    "Red Cells": "Anaemia, surgery, childbirth bleeding",
    "Plasma": "Bleeding and clotting problems, burns",
    "Platelets": "Cancer treatment, dengue, low platelet counts",
}

# Plasma (and, in this simplified model, platelets) follow the reverse ABO rule:
# AB plasma suits everyone, O plasma only suits O patients. Rh does not matter.
_PLASMA_BY_ABO = {"O": ["O", "A", "B", "AB"], "A": ["A", "AB"], "B": ["B", "AB"], "AB": ["AB"]}


def compatible_groups(recipient, component=DEFAULT_COMPONENT):
    """Donor blood groups whose `component` a patient of group `recipient` can receive."""
    if component in ("Plasma", "Platelets"):
        abo = recipient.rstrip("+-")
        return [g for g in BLOOD_GROUPS if g.rstrip("+-") in _PLASMA_BY_ABO[abo]]
    return COMPATIBLE_DONORS[recipient]


# Approximate city centres (lat, lng) used for the map and distance sorting
CITY_COORDS = {
    "lagos": (6.5244, 3.3792), "ikeja": (6.6018, 3.3515), "ibadan": (7.3775, 3.9470),
    "abuja": (9.0765, 7.3986), "enugu": (6.4584, 7.5464), "kano": (12.0022, 8.5920),
    "port harcourt": (4.8156, 7.0498), "benin city": (6.3350, 5.6037), "benin": (6.3350, 5.6037),
    "kaduna": (10.5105, 7.4165), "jos": (9.8965, 8.8583), "ilorin": (8.4966, 4.5421),
    "abeokuta": (7.1475, 3.3619), "owerri": (5.4840, 7.0351), "calabar": (4.9757, 8.3417),
    "uyo": (5.0377, 7.9128), "warri": (5.5160, 5.7500), "akure": (7.2571, 5.2058),
    "osogbo": (7.7827, 4.5418), "onitsha": (6.1498, 6.7857), "aba": (5.1066, 7.3667),
    "maiduguri": (11.8311, 13.1510), "sokoto": (13.0059, 5.2476), "zaria": (11.0855, 7.7199),
    "makurdi": (7.7322, 8.5391), "minna": (9.6152, 6.5470), "yola": (9.2035, 12.4954),
    "bauchi": (10.3158, 9.8442), "lokoja": (7.8023, 6.7333), "asaba": (6.2006, 6.7337),
    "ado ekiti": (7.6211, 5.2214), "awka": (6.2105, 7.0741), "abakaliki": (6.3249, 8.1137),
    "gombe": (10.2897, 11.1673), "katsina": (12.9908, 7.6018), "lafia": (8.4939, 8.5153),
}


def city_coords(city):
    return CITY_COORDS.get((city or "").strip().lower())


def distance_km(a, b):
    """Great-circle distance between two (lat, lng) points."""
    import math

    if not a or not b:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(6371 * 2 * math.asin(math.sqrt(h)))


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    is_active_account = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    donor = db.relationship("Donor", back_populates="user", uselist=False, cascade="all, delete-orphan")
    hospital = db.relationship("Hospital", back_populates="user", uselist=False, cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self):  # used by Flask-Login to block deactivated accounts
        return self.is_active_account

    @property
    def display_name(self):
        if self.donor:
            return self.donor.full_name
        if self.hospital:
            return self.hospital.name
        return "Administrator"


class Donor(db.Model):
    __tablename__ = "donors"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    blood_group = db.Column(db.String(3), nullable=False, index=True)
    gender = db.Column(db.String(10))
    date_of_birth = db.Column(db.Date)
    phone = db.Column(db.String(30), nullable=False)
    city = db.Column(db.String(80), nullable=False, index=True)
    state = db.Column(db.String(80))
    is_available = db.Column(db.Boolean, default=True, nullable=False)
    consent_to_contact = db.Column(db.Boolean, default=False, nullable=False)
    email_alerts = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    user = db.relationship("User", back_populates="donor")
    donations = db.relationship(
        "Donation", back_populates="donor", order_by="Donation.donation_date.desc()", cascade="all, delete-orphan"
    )

    @property
    def last_donation_date(self):
        return self.donations[0].donation_date if self.donations else None

    @property
    def next_eligible_date(self):
        last = self.last_donation_date
        if not last:
            return None
        return last + timedelta(days=current_app.config["DONATION_INTERVAL_DAYS"])

    @property
    def is_eligible(self):
        nxt = self.next_eligible_date
        return nxt is None or nxt <= date.today()

    @property
    def age(self):
        if not self.date_of_birth:
            return None
        t = date.today()
        dob = self.date_of_birth
        return t.year - dob.year - ((t.month, t.day) < (dob.month, dob.day))

    @property
    def masked_phone(self):
        p = self.phone or ""
        return ("*" * max(len(p) - 3, 0)) + p[-3:]

    BADGE_LEVELS = [
        (1, "First Drop", "bi-droplet-half"),
        (3, "Regular Hero", "bi-star-fill"),
        (5, "Silver Donor", "bi-award-fill"),
        (10, "Gold Lifesaver", "bi-trophy-fill"),
    ]

    @property
    def badges(self):
        n = len(self.donations)
        return [{"needed": need, "name": name, "icon": icon, "earned": n >= need} for need, name, icon in self.BADGE_LEVELS]

    @property
    def next_badge(self):
        return next((b for b in self.badges if not b["earned"]), None)

    @property
    def upcoming_appointment(self):
        return next(
            (a for a in sorted(self.appointments, key=lambda a: (a.date, a.time_slot))
             if a.status == "Booked" and a.date >= date.today()),
            None,
        )


class Hospital(db.Model):
    __tablename__ = "hospitals"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    registration_number = db.Column(db.String(60), unique=True, nullable=False)
    phone = db.Column(db.String(30), nullable=False)
    address = db.Column(db.String(255))
    city = db.Column(db.String(80), nullable=False)
    state = db.Column(db.String(80))
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    plan = db.Column(db.String(10), default="free", nullable=False)  # free | pro
    plan_until = db.Column(db.Date)  # last day of a paid Pro period

    user = db.relationship("User", back_populates="hospital")
    requests = db.relationship(
        "BloodRequest", back_populates="hospital", order_by="BloodRequest.created_at.desc()", cascade="all, delete-orphan"
    )
    payments = db.relationship("Payment", back_populates="hospital", order_by="Payment.created_at.desc()",
                               cascade="all, delete-orphan")

    @property
    def is_pro(self):
        return self.plan == "pro" and (self.plan_until is None or self.plan_until >= date.today())

    @property
    def plan_name(self):
        return "Pro" if self.is_pro else "Free"

    @property
    def counted_requests_this_month(self):
        """Routine and urgent requests made this calendar month (emergencies are never counted or limited)."""
        start = date.today().replace(day=1)
        return sum(1 for r in self.requests
                   if r.urgency != "Emergency" and r.status != REQ_CANCELLED and r.created_at and r.created_at.date() >= start)

    def free_requests_left(self, limit):
        return None if self.is_pro else max(limit - self.counted_requests_this_month, 0)

    def extend_pro(self, days):
        """Add a paid period, starting after any time already paid for."""
        if self.plan == "pro" and self.plan_until and self.plan_until >= date.today():
            start = self.plan_until + timedelta(days=1)
        else:
            start = date.today()
        self.plan = "pro"
        self.plan_until = start + timedelta(days=days - 1)


class Payment(db.Model):
    """A hospital's payment for a Pro plan (online by Paystack, or a bank transfer confirmed by the admin)."""

    __tablename__ = "payments"
    id = db.Column(db.Integer, primary_key=True)
    hospital_id = db.Column(db.Integer, db.ForeignKey("hospitals.id"), nullable=False)
    reference = db.Column(db.String(60), unique=True, nullable=False)
    period = db.Column(db.String(10), nullable=False)  # monthly | yearly
    amount_ngn = db.Column(db.Integer, nullable=False)
    method = db.Column(db.String(20), nullable=False)  # paystack | transfer | manual
    status = db.Column(db.String(20), nullable=False, default="Pending")  # Pending | Paid | Failed | Cancelled
    created_at = db.Column(db.DateTime, default=utcnow)
    paid_at = db.Column(db.DateTime)

    hospital = db.relationship("Hospital", back_populates="payments")

    @property
    def days(self):
        return 365 if self.period == "yearly" else 30


Hospital.coords = property(lambda self: city_coords(self.city))
Donor.coords = property(lambda self: city_coords(self.city))


class BloodBank(db.Model):
    """A blood bank branch that holds its own stock."""

    __tablename__ = "blood_banks"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    city = db.Column(db.String(80), nullable=False)
    address = db.Column(db.String(255))
    phone = db.Column(db.String(30))
    is_main = db.Column(db.Boolean, default=False, nullable=False)

    @staticmethod
    def main():
        return BloodBank.query.filter_by(is_main=True).first() or BloodBank.query.order_by(BloodBank.id).first()

    @property
    def coords(self):
        return city_coords(self.city)


class BloodInventory(db.Model):
    """A batch (bag or set of bags) of one blood group and component, at one branch."""

    __tablename__ = "blood_inventory"
    id = db.Column(db.Integer, primary_key=True)
    blood_group = db.Column(db.String(3), nullable=False, index=True)
    component = db.Column(db.String(20), nullable=False, default=DEFAULT_COMPONENT, index=True)
    units = db.Column(db.Integer, nullable=False)
    collection_date = db.Column(db.Date, nullable=False, default=date.today)
    expiry_date = db.Column(db.Date, nullable=False)
    source = db.Column(db.String(120))
    donation_id = db.Column(db.Integer, db.ForeignKey("donations.id"))
    bank_id = db.Column(db.Integer, db.ForeignKey("blood_banks.id"), index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("blood_inventory.id"))  # batch it was split from (transfers)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    donation = db.relationship("Donation", back_populates="inventory_batch")
    bank = db.relationship("BloodBank", backref="batches")
    parent = db.relationship("BloodInventory", remote_side=[id], backref="children")
    issues = db.relationship("Issue", back_populates="batch", order_by="Issue.created_at")

    @property
    def code(self):
        return f"DBB-{self.id:06d}"

    @staticmethod
    def id_from_code(code):
        code = (code or "").strip().upper().replace("DBB-", "").replace("DBB", "")
        return int(code) if code.isdigit() else None

    @property
    def is_expired(self):
        return self.expiry_date < date.today()

    @property
    def origin(self):
        """Walk back through transfers to the original batch."""
        b = self
        while b.parent is not None:
            b = b.parent
        return b

    @staticmethod
    def usable_query(group=None, component=None, bank_id=None):
        q = BloodInventory.query.filter(BloodInventory.units > 0, BloodInventory.expiry_date >= date.today())
        if group:
            q = q.filter(BloodInventory.blood_group == group)
        if component:
            q = q.filter(BloodInventory.component == component)
        if bank_id:
            q = q.filter(BloodInventory.bank_id == bank_id)
        return q

    @staticmethod
    def units_available(group, component=DEFAULT_COMPONENT, bank_id=None):
        return sum(b.units for b in BloodInventory.usable_query(group, component, bank_id))

    @staticmethod
    def summary(component=None, bank_id=None):
        """Usable units per blood group (all components unless one is given)."""
        totals = {g: 0 for g in BLOOD_GROUPS}
        for b in BloodInventory.usable_query(component=component, bank_id=bank_id):
            totals[b.blood_group] = totals.get(b.blood_group, 0) + b.units
        return totals

    @staticmethod
    def matrix(bank_id=None):
        """{component: {group: units}} of usable stock."""
        m = {c: {g: 0 for g in BLOOD_GROUPS} for c in COMPONENT_NAMES}
        for b in BloodInventory.usable_query(bank_id=bank_id):
            m.setdefault(b.component, {g: 0 for g in BLOOD_GROUPS})[b.blood_group] += b.units
        return m

    @staticmethod
    def deduct(group, units, component=DEFAULT_COMPONENT, request=None, bank_id=None):
        """Remove `units` from stock using the batches that expire first, recording each issue."""
        if BloodInventory.units_available(group, component, bank_id) < units:
            raise ValueError("Insufficient stock")
        remaining = units
        taken = []
        for batch in BloodInventory.usable_query(group, component, bank_id).order_by(
            BloodInventory.expiry_date.asc(), BloodInventory.id.asc()
        ):
            take = min(batch.units, remaining)
            batch.units -= take
            remaining -= take
            taken.append((batch, take))
            if request is not None:
                db.session.add(Issue(request=request, batch=batch, units=take))
            if remaining == 0:
                break
        return taken


class BloodRequest(db.Model):
    __tablename__ = "blood_requests"
    id = db.Column(db.Integer, primary_key=True)
    hospital_id = db.Column(db.Integer, db.ForeignKey("hospitals.id"), nullable=False)
    blood_group = db.Column(db.String(3), nullable=False)
    component = db.Column(db.String(20), nullable=False, default=DEFAULT_COMPONENT)
    units = db.Column(db.Integer, nullable=False)
    urgency = db.Column(db.String(20), nullable=False, default="Routine")
    patient_reference = db.Column(db.String(60))  # internal hospital reference, not patient name
    reason = db.Column(db.String(255))
    required_by = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default=REQ_PENDING, index=True)
    admin_note = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    hospital = db.relationship("Hospital", back_populates="requests")
    issues = db.relationship("Issue", back_populates="request", cascade="all, delete-orphan")

    @property
    def stock_now(self):
        return BloodInventory.units_available(self.blood_group, self.component)


class Issue(db.Model):
    """Units taken from a specific batch to fill a request (for bag-to-patient tracing)."""

    __tablename__ = "issues"
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("blood_requests.id"), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("blood_inventory.id"), nullable=False)
    units = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    request = db.relationship("BloodRequest", back_populates="issues")
    batch = db.relationship("BloodInventory", back_populates="issues")


class Transfer(db.Model):
    """Stock moved between blood bank branches."""

    __tablename__ = "transfers"
    id = db.Column(db.Integer, primary_key=True)
    from_bank_id = db.Column(db.Integer, db.ForeignKey("blood_banks.id"), nullable=False)
    to_bank_id = db.Column(db.Integer, db.ForeignKey("blood_banks.id"), nullable=False)
    blood_group = db.Column(db.String(3), nullable=False)
    component = db.Column(db.String(20), nullable=False, default=DEFAULT_COMPONENT)
    units = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utcnow)

    from_bank = db.relationship("BloodBank", foreign_keys=[from_bank_id])
    to_bank = db.relationship("BloodBank", foreign_keys=[to_bank_id])


class EmailLog(db.Model):
    """Every email the system sends (or would send if email is not set up)."""

    __tablename__ = "email_log"
    id = db.Column(db.Integer, primary_key=True)
    to_address = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(40), nullable=False, default="Pending")  # Pending, Sent, Failed, Not sent ...
    error = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utcnow)


class Donation(db.Model):
    __tablename__ = "donations"
    id = db.Column(db.Integer, primary_key=True)
    donor_id = db.Column(db.Integer, db.ForeignKey("donors.id"), nullable=False)
    donation_date = db.Column(db.Date, nullable=False, default=date.today)
    units = db.Column(db.Integer, nullable=False, default=1)
    location = db.Column(db.String(120))
    notes = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utcnow)

    donor = db.relationship("Donor", back_populates="donations")
    inventory_batch = db.relationship("BloodInventory", back_populates="donation", uselist=False)
    appointment = db.relationship("Appointment", back_populates="donation", uselist=False)


# ------------------------------------------------------------------ notifications
class Notification(db.Model):
    """An in-app message shown under the bell icon."""

    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    message = db.Column(db.String(255), nullable=False)
    link = db.Column(db.String(255))
    level = db.Column(db.String(20), default="info")  # info, success, warning, danger
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    user = db.relationship("User", backref=db.backref("notifications", cascade="all, delete-orphan", lazy="dynamic"))

    @staticmethod
    def send(users, message, link=None, level="info", email_subject=None):
        """Queue a notification for one user or a list of users (caller commits).

        With `email_subject`, the message is also emailed to each user who accepts email alerts.
        """
        from .mailer import queue_email

        if isinstance(users, User):
            users = [users]
        for u in users:
            if u is None:
                continue
            db.session.add(Notification(user=u, message=message[:255], link=link, level=level))
            if email_subject and (u.donor is None or u.donor.email_alerts):
                queue_email(u.email, email_subject, message, link)

    @staticmethod
    def to_admins(message, link=None, level="info", email_subject=None):
        Notification.send(User.query.filter_by(role=ROLE_ADMIN).all(), message, link, level, email_subject)


# ------------------------------------------------------------------ appointments
APPT_BOOKED, APPT_COMPLETED, APPT_CANCELLED, APPT_NO_SHOW = "Booked", "Completed", "Cancelled", "No-show"
APPOINTMENT_STATUSES = [APPT_BOOKED, APPT_COMPLETED, APPT_CANCELLED, APPT_NO_SHOW]
APPOINTMENT_SLOTS = ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00"]
DONATION_SITES = ["Central Blood Bank", "Mobile drive - City Centre", "Mobile drive - University Campus"]
SLOT_CAPACITY = 3  # donors per site per time slot
BOOKING_WINDOW_DAYS = 60


class Appointment(db.Model):
    __tablename__ = "appointments"
    id = db.Column(db.Integer, primary_key=True)
    donor_id = db.Column(db.Integer, db.ForeignKey("donors.id"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    time_slot = db.Column(db.String(5), nullable=False)
    site = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default=APPT_BOOKED)
    notes = db.Column(db.String(255))
    appeal_id = db.Column(db.Integer, db.ForeignKey("appeals.id"))
    donation_id = db.Column(db.Integer, db.ForeignKey("donations.id"))
    created_at = db.Column(db.DateTime, default=utcnow)

    donor = db.relationship("Donor", backref=db.backref("appointments", cascade="all, delete-orphan",
                                                         order_by="Appointment.date.desc()"))
    appeal = db.relationship("Appeal")
    donation = db.relationship("Donation", back_populates="appointment")

    @staticmethod
    def booked_count(day, slot, site):
        return Appointment.query.filter_by(date=day, time_slot=slot, site=site, status=APPT_BOOKED).count()


# ------------------------------------------------------------------ emergency appeals
class Appeal(db.Model):
    """A call-out to matching donors when stock is too low for a need."""

    __tablename__ = "appeals"
    id = db.Column(db.Integer, primary_key=True)
    blood_group = db.Column(db.String(3), nullable=False)  # the patient's group
    city = db.Column(db.String(80))  # None = all cities
    units_needed = db.Column(db.Integer, nullable=False, default=1)
    message = db.Column(db.String(255))
    request_id = db.Column(db.Integer, db.ForeignKey("blood_requests.id"))
    is_open = db.Column(db.Boolean, default=True, nullable=False)
    donors_notified = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=utcnow)

    request = db.relationship("BloodRequest")
    responses = db.relationship("AppealResponse", back_populates="appeal", cascade="all, delete-orphan",
                                order_by="AppealResponse.created_at.desc()")

    def matching_donors_query(self):
        q = Donor.query.join(Donor.user).filter(
            User.is_active_account.is_(True),
            Donor.is_available.is_(True),
            Donor.blood_group.in_(COMPATIBLE_DONORS[self.blood_group]),
        )
        if self.city:
            q = q.filter(Donor.city.ilike(f"%{self.city}%"))
        return q

    def matches(self, donor):
        return donor.blood_group in COMPATIBLE_DONORS[self.blood_group] and (
            not self.city or self.city.lower() in (donor.city or "").lower()
        )

    def response_of(self, donor):
        return next((r for r in self.responses if r.donor_id == donor.id), None)

    @property
    def yes_count(self):
        return sum(1 for r in self.responses if r.response == "Yes")


class AppealResponse(db.Model):
    __tablename__ = "appeal_responses"
    __table_args__ = (db.UniqueConstraint("appeal_id", "donor_id"),)
    id = db.Column(db.Integer, primary_key=True)
    appeal_id = db.Column(db.Integer, db.ForeignKey("appeals.id"), nullable=False)
    donor_id = db.Column(db.Integer, db.ForeignKey("donors.id"), nullable=False)
    response = db.Column(db.String(10), nullable=False)  # Yes / No
    created_at = db.Column(db.DateTime, default=utcnow)

    appeal = db.relationship("Appeal", back_populates="responses")
    donor = db.relationship("Donor")


# ------------------------------------------------------------------ audit trail
class AuditLog(db.Model):
    """Who did what, and when: especially access to donor personal data."""

    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(60), nullable=False, index=True)
    details = db.Column(db.String(255))
    ip_address = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, default=utcnow, index=True)

    user = db.relationship("User")

    @staticmethod
    def record(action, details="", user=None):
        """Queue an audit entry for the current request (caller commits)."""
        from flask import has_request_context, request
        from flask_login import current_user

        if user is None and has_request_context() and current_user.is_authenticated:
            user = current_user._get_current_object()
        ip = request.remote_addr if has_request_context() else None
        db.session.add(AuditLog(user=user, action=action, details=(details or "")[:255], ip_address=ip))
