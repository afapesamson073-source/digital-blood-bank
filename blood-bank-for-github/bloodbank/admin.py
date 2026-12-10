import csv
import io
import secrets
from collections import OrderedDict
from datetime import date, timedelta

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from sqlalchemy import func

from .models import (
    COMPONENT_HELP,
    COMPONENTS,
    DEFAULT_COMPONENT,
    BloodBank,
    EmailLog,
    Issue,
    Transfer,
    city_coords,
    APPOINTMENT_STATUSES,
    APPT_BOOKED,
    APPT_CANCELLED,
    APPT_COMPLETED,
    APPT_NO_SHOW,
    BLOOD_GROUPS,
    COMPATIBLE_DONORS,
    REQ_APPROVED,
    REQ_FULFILLED,
    REQ_PENDING,
    REQ_REJECTED,
    REQUEST_STATUSES,
    ROLE_ADMIN,
    Appeal,
    Appointment,
    AuditLog,
    BloodInventory,
    BloodRequest,
    Donation,
    Donor,
    Hospital,
    Notification,
    Payment,
    User,
    db,
)
from .utils import parse_date, parse_positive_int, role_required

bp = Blueprint("admin", __name__)

LOW_STOCK_THRESHOLD = 5


def _back(default_endpoint, **kw):
    return redirect(request.referrer or url_for(default_endpoint, **kw))


@bp.route("/")
@role_required(ROLE_ADMIN)
def dashboard():
    summary = BloodInventory.summary()
    soon = date.today() + timedelta(days=7)
    expiring = (
        BloodInventory.usable_query().filter(BloodInventory.expiry_date <= soon).order_by(BloodInventory.expiry_date).all()
    )
    stats = {
        "donors": Donor.query.count(),
        "available_donors": Donor.query.filter_by(is_available=True).count(),
        "hospitals": Hospital.query.count(),
        "unverified_hospitals": Hospital.query.filter_by(is_verified=False).count(),
        "pending_requests": BloodRequest.query.filter_by(status=REQ_PENDING).count(),
        "units": sum(summary.values()),
        "donations_30d": Donation.query.filter(Donation.donation_date >= date.today() - timedelta(days=30)).count(),
    }
    pending = (
        BloodRequest.query.filter_by(status=REQ_PENDING)
        .order_by(
            db.case((BloodRequest.urgency == "Emergency", 0), (BloodRequest.urgency == "Urgent", 1), else_=2),
            BloodRequest.created_at,
        )
        .limit(8)
        .all()
    )
    todays_appointments = (
        Appointment.query.filter_by(date=date.today(), status=APPT_BOOKED).order_by(Appointment.time_slot).all()
    )
    open_appeals = Appeal.query.filter_by(is_open=True).order_by(Appeal.created_at.desc()).all()
    low_stock = [g for g, n in summary.items() if n < LOW_STOCK_THRESHOLD]
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        summary=summary,
        matrix=BloodInventory.matrix(),
        emails_waiting=EmailLog.query.filter(EmailLog.status.like("Not sent: email%")).count(),
        pending=pending,
        expiring=expiring,
        low_stock=low_stock,
        threshold=LOW_STOCK_THRESHOLD,
        todays_appointments=todays_appointments,
        open_appeals=open_appeals,
    )


# ---------------------------------------------------------------- donors
@bp.route("/donors")
@role_required(ROLE_ADMIN)
def donors():
    q = Donor.query.join(Donor.user)
    term = request.args.get("q", "").strip()
    group = request.args.get("blood_group", "")
    if term:
        like = f"%{term}%"
        q = q.filter(db.or_(Donor.full_name.ilike(like), Donor.city.ilike(like), User.email.ilike(like)))
    if group in BLOOD_GROUPS:
        q = q.filter(Donor.blood_group == group)
    return render_template("admin/donors.html", donors=q.order_by(Donor.full_name).all(), term=term, group=group)


@bp.route("/donors/<int:donor_id>", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def donor_detail(donor_id):
    donor = db.get_or_404(Donor, donor_id)
    if request.method == "POST":
        f = request.form
        old_group = donor.blood_group
        if f.get("blood_group") in BLOOD_GROUPS:
            donor.blood_group = f["blood_group"]
        donor.full_name = f.get("full_name", donor.full_name).strip() or donor.full_name
        donor.phone = f.get("phone", donor.phone).strip() or donor.phone
        donor.city = f.get("city", donor.city).strip() or donor.city
        donor.is_available = bool(f.get("is_available"))
        details = f"donor #{donor.id}"
        if old_group != donor.blood_group:
            details += f" blood group {old_group} -> {donor.blood_group}"
        AuditLog.record("donor_updated", details)
        db.session.commit()
        flash("Donor record updated.", "success")
        return redirect(url_for("admin.donor_detail", donor_id=donor.id))
    return render_template("admin/donor_detail.html", donor=donor)


@bp.route("/users/<int:user_id>/toggle-active", methods=["POST"])
@role_required(ROLE_ADMIN)
def toggle_user_active(user_id):
    user = db.get_or_404(User, user_id)
    if user.role == ROLE_ADMIN:
        flash("Administrator accounts cannot be deactivated here.", "warning")
    else:
        user.is_active_account = not user.is_active_account
        AuditLog.record("account_" + ("activated" if user.is_active_account else "deactivated"), user.email)
        db.session.commit()
        flash(f"{user.display_name} has been {'activated' if user.is_active_account else 'deactivated'}.", "success")
    return _back("admin.dashboard")


@bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
@role_required(ROLE_ADMIN)
def reset_password(user_id):
    user = db.get_or_404(User, user_id)
    if user.role == ROLE_ADMIN:
        flash("Administrators change their own password from the account menu.", "warning")
        return _back("admin.dashboard")
    temp = "Temp-" + secrets.token_hex(3) + "-" + str(secrets.randbelow(9000) + 1000)
    user.set_password(temp)
    AuditLog.record("password_reset", user.email)
    Notification.send(user, "Your password was reset by the blood bank. Please change it after you log in.",
                      url_for("auth.change_password"), "warning")
    db.session.commit()
    flash(f"Temporary password for {user.email}: {temp}. Give it to the user privately; "
          "it will not be shown again. Ask them to change it after logging in.", "warning")
    return _back("admin.dashboard")


# ---------------------------------------------------------------- hospitals
@bp.route("/hospitals")
@role_required(ROLE_ADMIN)
def hospitals():
    hs = Hospital.query.order_by(Hospital.is_verified, Hospital.name).all()
    return render_template("admin/hospitals.html", hospitals=hs)


@bp.route("/hospitals/<int:hospital_id>/verify", methods=["POST"])
@role_required(ROLE_ADMIN)
def verify_hospital(hospital_id):
    h = db.get_or_404(Hospital, hospital_id)
    h.is_verified = not h.is_verified
    AuditLog.record("hospital_" + ("verified" if h.is_verified else "unverified"), h.name)
    if h.is_verified:
        Notification.send(h.user, "Your hospital has been verified. You can now search donors and request blood.",
                          url_for("hospital.dashboard"), "success")
    else:
        Notification.send(h.user, "Your hospital's verification was revoked. Contact the blood bank for details.",
                          url_for("hospital.dashboard"), "danger")
    db.session.commit()
    flash(f"{h.name} is now {'verified' if h.is_verified else 'unverified'}.", "success")
    return redirect(url_for("admin.hospitals"))


# ---------------------------------------------------------------- plans & payments
@bp.route("/payments")
@role_required(ROLE_ADMIN)
def payments():
    from . import billing as plans

    pending = Payment.query.filter_by(status="Pending").order_by(Payment.created_at.desc()).all()
    history = Payment.query.filter(Payment.status != "Pending").order_by(Payment.created_at.desc()).limit(100).all()
    hs = Hospital.query.order_by(Hospital.name).all()
    paid = [p for p in history if p.status == "Paid"]
    month_start = date.today().replace(day=1)
    stats = {
        "pro": sum(1 for h in hs if h.is_pro),
        "free": sum(1 for h in hs if not h.is_pro),
        "month": sum(p.amount_ngn for p in paid if p.paid_at and p.paid_at.date() >= month_start),
        "total": sum(p.amount_ngn for p in paid),
    }
    return render_template("admin/payments.html", pending=pending, history=history, hospitals=hs, stats=stats,
                           online=plans.paystack_configured(), monthly=plans.price("monthly"),
                           yearly=plans.price("yearly"))


@bp.route("/payments/<int:payment_id>/<action>", methods=["POST"])
@role_required(ROLE_ADMIN)
def payment_action(payment_id, action):
    from . import billing as plans

    p = db.get_or_404(Payment, payment_id)
    if p.status != "Pending":
        flash("That payment has already been handled.", "warning")
    elif action == "confirm":
        plans.activate(p, by_admin=True)
        flash(f"Payment {p.reference} confirmed. {p.hospital.name} is on Pro until {p.hospital.plan_until:%d %b %Y}.",
              "success")
    elif action == "cancel":
        p.status = "Cancelled"
        AuditLog.record("plan_payment_cancelled", f"{p.hospital.name}: ref {p.reference}")
        Notification.send(p.hospital.user, f"Your Pro payment request {p.reference} was cancelled by the blood bank.",
                          url_for("hospital.billing"), "warning")
        db.session.commit()
        flash(f"Payment request {p.reference} cancelled.", "info")
    else:
        return render_template("error.html", code=404, message="Unknown action."), 404
    return redirect(url_for("admin.payments"))


@bp.route("/hospitals/<int:hospital_id>/plan", methods=["POST"])
@role_required(ROLE_ADMIN)
def set_plan(hospital_id):
    from . import billing as plans

    h = db.get_or_404(Hospital, hospital_id)
    action = request.form.get("action")
    if action in ("monthly", "yearly"):
        p = plans.new_payment(h, action, "manual")
        plans.activate(p, by_admin=True)
        flash(f"{h.name} is on Pro until {h.plan_until:%d %b %Y}.", "success")
    elif action == "free":
        h.plan, h.plan_until = "free", None
        AuditLog.record("plan_downgraded", h.name)
        Notification.send(h.user, "Your hospital is now on the Free plan.", url_for("hospital.billing"), "info")
        db.session.commit()
        flash(f"{h.name} moved to the Free plan.", "info")
    else:
        flash("Choose a plan.", "danger")
    return redirect(request.referrer or url_for("admin.payments"))


# ---------------------------------------------------------------- inventory
@bp.route("/inventory", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def inventory():
    if request.method == "POST":
        f = request.form
        group = f.get("blood_group")
        units = parse_positive_int(f.get("units"), maximum=500)
        collected = parse_date(f.get("collection_date")) or date.today()
        expiry = parse_date(f.get("expiry_date")) or collected + timedelta(
            days=current_app.config["BLOOD_SHELF_LIFE_DAYS"]
        )
        component = f.get("component") if f.get("component") in COMPONENTS else DEFAULT_COMPONENT
        bank = db.session.get(BloodBank, f.get("bank_id", type=int) or 0) or BloodBank.main()
        if not parse_date(f.get("expiry_date")):
            expiry = collected + timedelta(days=COMPONENTS[component])
        if group not in BLOOD_GROUPS or units is None:
            flash("Select a blood group and enter a valid number of units (1–500).", "danger")
        elif expiry < collected:
            flash("Expiry date cannot be before collection date.", "danger")
        else:
            source = f.get("source", "").strip() or "Manual entry"
            batch = BloodInventory(blood_group=group, component=component, units=units, collection_date=collected,
                                   expiry_date=expiry, source=source, bank=bank)
            db.session.add(batch)
            AuditLog.record("stock_added", f"{units} x {group} {component} at {bank.name} ({source})")
            db.session.commit()
            flash(f"Added {units} unit(s) of {group} {component.lower()} to {bank.name} as bag {batch.code}. "
                  "Print its QR label from the table below.", "success")
        return redirect(url_for("admin.inventory"))

    show = request.args.get("show", "active")
    bank_id = request.args.get("bank", type=int)
    component = request.args.get("component", "")
    q = BloodInventory.query
    if show == "active":
        q = BloodInventory.usable_query()
    elif show == "expired":
        q = q.filter(BloodInventory.expiry_date < date.today(), BloodInventory.units > 0)
    if bank_id:
        q = q.filter(BloodInventory.bank_id == bank_id)
    if component in COMPONENTS:
        q = q.filter(BloodInventory.component == component)
    batches = q.order_by(BloodInventory.expiry_date).all()
    banks = BloodBank.query.order_by(BloodBank.is_main.desc(), BloodBank.name).all()
    return render_template(
        "admin/inventory.html", batches=batches, matrix=BloodInventory.matrix(bank_id), show=show,
        banks=banks, bank_id=bank_id, component=component, shelf_lives=COMPONENTS,
        component_help=COMPONENT_HELP,
    )


@bp.route("/inventory/<int:batch_id>", methods=["POST"])
@role_required(ROLE_ADMIN)
def update_batch(batch_id):
    batch = db.get_or_404(BloodInventory, batch_id)
    action = request.form.get("action")
    if action == "discard":
        AuditLog.record("stock_discarded", f"batch #{batch.id}: {batch.units} x {batch.blood_group}")
        batch.units = 0
        flash(f"Batch #{batch.id} discarded.", "info")
    else:
        try:
            units = int(request.form.get("units", ""))
            if units < 0:
                raise ValueError
        except ValueError:
            flash("Units must be zero or a positive whole number.", "danger")
            return redirect(url_for("admin.inventory"))
        AuditLog.record("stock_adjusted", f"batch #{batch.id} {batch.blood_group}: {batch.units} -> {units} units")
        batch.units = units
        new_expiry = parse_date(request.form.get("expiry_date"))
        if new_expiry:
            batch.expiry_date = new_expiry
        flash(f"Batch #{batch.id} updated.", "success")
    db.session.commit()
    return _back("admin.inventory")


@bp.route("/inventory/discard-expired", methods=["POST"])
@role_required(ROLE_ADMIN)
def discard_expired():
    expired = BloodInventory.query.filter(BloodInventory.expiry_date < date.today(), BloodInventory.units > 0).all()
    total = sum(b.units for b in expired)
    for b in expired:
        b.units = 0
    AuditLog.record("stock_discarded", f"{total} expired unit(s) from {len(expired)} batch(es)")
    db.session.commit()
    flash(f"Discarded {total} expired unit(s) from {len(expired)} batch(es).", "info")
    return redirect(url_for("admin.inventory"))


# ---------------------------------------------------------------- requests
@bp.route("/requests")
@role_required(ROLE_ADMIN)
def requests():
    status = request.args.get("status", "")
    q = BloodRequest.query
    if status in REQUEST_STATUSES:
        q = q.filter_by(status=status)
    reqs = q.order_by(BloodRequest.created_at.desc()).all()
    return render_template(
        "admin/requests.html", requests=reqs, status=status, statuses=REQUEST_STATUSES, matrix=BloodInventory.matrix()
    )


@bp.route("/requests/<int:req_id>/<action>", methods=["POST"])
@role_required(ROLE_ADMIN)
def process_request(req_id, action):
    req = db.get_or_404(BloodRequest, req_id)
    note = request.form.get("admin_note", "").strip() or None
    hospital_user = req.hospital.user
    link = url_for("hospital.requests")

    if action == "approve":
        if req.status != REQ_PENDING:
            flash("Only pending requests can be approved.", "warning")
        else:
            what = f"{req.blood_group} {req.component.lower()}"
            try:
                BloodInventory.deduct(req.blood_group, req.units, req.component, request=req)
            except ValueError:
                available = BloodInventory.units_available(req.blood_group, req.component)
                flash(
                    f"Cannot approve: only {available} unit(s) of {what} in stock, {req.units} requested. "
                    "You can send an emergency appeal to matching donors, or transfer stock from another branch.",
                    "danger",
                )
                return _back("admin.requests")
            req.status = REQ_APPROVED
            req.admin_note = note
            AuditLog.record("request_approved", f"#{req.id} {req.units} x {what} for {req.hospital.name}")
            Notification.send(hospital_user, f"Request #{req.id} approved: {req.units} unit(s) of {what} "
                              "reserved for you." + (f" Note: {note}" if note else ""), link, "success",
                              email_subject=f"Blood request #{req.id} approved")
            db.session.flush()
            left = BloodInventory.units_available(req.blood_group, req.component)
            if left < LOW_STOCK_THRESHOLD:
                Notification.to_admins(f"Low stock: only {left} unit(s) of {what} left.",
                                       url_for("admin.inventory"), "warning")
            db.session.commit()
            flash(f"Request #{req.id} approved; {req.units} unit(s) of {what} reserved from stock.", "success")
    elif action == "reject":
        if req.status != REQ_PENDING:
            flash("Only pending requests can be rejected.", "warning")
        else:
            req.status = REQ_REJECTED
            req.admin_note = note
            AuditLog.record("request_rejected", f"#{req.id} for {req.hospital.name}" + (f": {note}" if note else ""))
            Notification.send(hospital_user, f"Request #{req.id} ({req.units} x {req.blood_group} {req.component.lower()}) "
                              "was rejected." + (f" Reason: {note}" if note else ""), link, "danger",
                              email_subject=f"Blood request #{req.id} rejected")
            db.session.commit()
            flash(f"Request #{req.id} rejected.", "info")
    elif action == "fulfil":
        if req.status != REQ_APPROVED:
            flash("Only approved requests can be marked as fulfilled.", "warning")
        else:
            req.status = REQ_FULFILLED
            if note:
                req.admin_note = note
            AuditLog.record("request_fulfilled", f"#{req.id} for {req.hospital.name}")
            Notification.send(hospital_user, f"Request #{req.id}: {req.units} unit(s) of {req.blood_group} "
                              f"{req.component.lower()} have been dispatched.", link, "success",
                              email_subject=f"Blood request #{req.id} dispatched")
            db.session.commit()
            flash(f"Request #{req.id} marked as fulfilled (blood dispatched).", "success")
    else:
        flash("Unknown action.", "danger")
    return _back("admin.requests")


# ---------------------------------------------------------------- donations
def record_donation(donor, when, units=1, location=None, notes=None, add_to_inventory=True, bank=None):
    """Create a Donation (and its whole-blood stock batch at `bank`). Caller commits."""
    donation = Donation(donor=donor, donation_date=when, units=units, location=location, notes=notes)
    db.session.add(donation)
    if add_to_inventory:
        db.session.add(
            BloodInventory(
                blood_group=donor.blood_group,
                component=DEFAULT_COMPONENT,
                units=units,
                collection_date=when,
                expiry_date=when + timedelta(days=current_app.config["BLOOD_SHELF_LIFE_DAYS"]),
                source=f"Donation by {donor.full_name}",
                donation=donation,
                bank=bank or BloodBank.main(),
            )
        )
    AuditLog.record("donation_recorded", f"{units} x {donor.blood_group} from donor #{donor.id} on {when}")
    db.session.flush()
    Notification.send(
        donor.user,
        f"Thank you for donating on {when:%d %b %Y}! Your certificate is ready.",
        url_for("donor.certificate", donation_id=donation.id),
        "success",
        email_subject="Thank you for donating blood",
    )
    return donation


@bp.route("/donations", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def donations():
    if request.method == "POST":
        f = request.form
        donor = db.session.get(Donor, parse_positive_int(f.get("donor_id"), maximum=10**9) or 0)
        units = parse_positive_int(f.get("units"), maximum=2) or 1
        when = parse_date(f.get("donation_date")) or date.today()
        if not donor:
            flash("Select a valid donor.", "danger")
        elif when > date.today():
            flash("Donation date cannot be in the future.", "danger")
        elif not donor.is_eligible and when >= (donor.last_donation_date or date.min) and not f.get("override"):
            flash(
                f"{donor.full_name} is not eligible until {donor.next_eligible_date:%d %b %Y}. "
                "Tick 'override' to record anyway.",
                "warning",
            )
        else:
            record_donation(donor, when, units, f.get("location", "").strip() or None,
                            f.get("notes", "").strip() or None, f.get("add_to_inventory", "1") == "1",
                            bank=db.session.get(BloodBank, request.form.get("bank_id", type=int) or 0))
            db.session.commit()
            flash(f"Recorded {units} unit(s) of {donor.blood_group} from {donor.full_name}.", "success")
        return redirect(url_for("admin.donations"))

    recent = Donation.query.order_by(Donation.donation_date.desc(), Donation.id.desc()).limit(100).all()
    all_donors = Donor.query.order_by(Donor.full_name).all()
    return render_template(
        "admin/donations.html", donations=recent, donors=all_donors, preselect=request.args.get("donor_id", type=int),
        banks=BloodBank.query.order_by(BloodBank.is_main.desc(), BloodBank.name).all(),
    )


# ---------------------------------------------------------------- appointments
@bp.route("/appointments")
@role_required(ROLE_ADMIN)
def appointments():
    view = request.args.get("view", "upcoming")
    q = Appointment.query
    if view == "today":
        q = q.filter(Appointment.date == date.today())
    elif view == "upcoming":
        q = q.filter(Appointment.date >= date.today(), Appointment.status == APPT_BOOKED)
    elif view == "overdue":
        q = q.filter(Appointment.date < date.today(), Appointment.status == APPT_BOOKED)
    elif view == "past":
        q = q.filter(Appointment.status != APPT_BOOKED)
    order = Appointment.date.desc() if view == "past" else Appointment.date
    appts = q.order_by(order, Appointment.time_slot).limit(300).all()
    counts = {
        "today": Appointment.query.filter_by(date=date.today(), status=APPT_BOOKED).count(),
        "overdue": Appointment.query.filter(Appointment.date < date.today(), Appointment.status == APPT_BOOKED).count(),
    }
    return render_template("admin/appointments.html", appointments=appts, view=view, counts=counts)


@bp.route("/appointments/<int:appt_id>/<action>", methods=["POST"])
@role_required(ROLE_ADMIN)
def process_appointment(appt_id, action):
    appt = db.get_or_404(Appointment, appt_id)
    if appt.status != APPT_BOOKED:
        flash("This appointment has already been closed.", "warning")
        return _back("admin.appointments")
    donor = appt.donor
    if action == "complete":
        if appt.date > date.today():
            flash("An appointment can only be completed on or after its date.", "warning")
            return _back("admin.appointments")
        units = parse_positive_int(request.form.get("units"), maximum=2) or 1
        passed = request.form.get("passed_screening", "1") == "1"
        donation = record_donation(
            donor, appt.date, units, appt.site, request.form.get("notes", "").strip() or None, add_to_inventory=passed
        )
        appt.status = APPT_COMPLETED
        appt.donation = donation
        flash(f"Donation from {donor.full_name} recorded" + (" and added to stock." if passed else
                                                             " (not added to stock: failed screening)."), "success")
    elif action == "noshow":
        appt.status = APPT_NO_SHOW
        AuditLog.record("appointment_no_show", f"#{appt.id} donor #{donor.id}")
        flash(f"Marked {donor.full_name} as a no-show.", "info")
    elif action == "cancel":
        appt.status = APPT_CANCELLED
        Notification.send(donor.user, f"Your donation appointment on {appt.date:%d %b} at {appt.time_slot} was "
                          "cancelled by the blood bank. Please book another time.", url_for("donor.appointments"),
                          "warning", email_subject="Your donation appointment was cancelled")
        AuditLog.record("appointment_cancelled", f"#{appt.id} donor #{donor.id}")
        flash("Appointment cancelled and the donor notified.", "info")
    else:
        flash("Unknown action.", "danger")
        return _back("admin.appointments")
    db.session.commit()
    return _back("admin.appointments")


# ---------------------------------------------------------------- emergency appeals
@bp.route("/appeals", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def appeals():
    if request.method == "POST":
        f = request.form
        group = f.get("blood_group")
        units = parse_positive_int(f.get("units_needed"), maximum=100)
        city = f.get("city", "").strip() or None
        req = db.session.get(BloodRequest, f.get("request_id", type=int) or 0)
        if group not in BLOOD_GROUPS or units is None:
            flash("Choose the patient's blood group and the number of units needed.", "danger")
            return redirect(url_for("admin.appeals"))
        appeal = Appeal(blood_group=group, units_needed=units, city=city, request=req,
                        message=f.get("message", "").strip() or None)
        db.session.add(appeal)
        db.session.flush()
        targets = [d for d in appeal.matching_donors_query().all() if d.is_eligible]
        where = f" in {city}" if city else ""
        Notification.send(
            [d.user for d in targets],
            f"Urgent appeal: a patient with blood group {group} needs blood{where}, and your blood group can help. "
            "Can you donate?",
            url_for("donor.dashboard"),
            "danger",
            email_subject=f"Urgent: {group} blood needed{where}",
        )
        appeal.donors_notified = len(targets)
        AuditLog.record("appeal_sent", f"#{appeal.id} {group}{where}: {len(targets)} donor(s) notified")
        db.session.commit()
        if targets:
            flash(f"Appeal sent to {len(targets)} matching, eligible donor(s).", "success")
        else:
            flash("Appeal created, but no available, eligible donors match. Try leaving the city blank.", "warning")
        return redirect(url_for("admin.appeal_detail", appeal_id=appeal.id))

    req = db.session.get(BloodRequest, request.args.get("request_id", type=int) or 0)
    prefill = {}
    if req:
        shortfall = max(req.units - BloodInventory.units_available(req.blood_group, req.component), 1)
        prefill = {"blood_group": req.blood_group, "units_needed": shortfall, "city": req.hospital.city,
                   "request_id": req.id,
                   "message": f"Needed for a {req.urgency.lower()} request from {req.hospital.name}."}
    all_appeals = Appeal.query.order_by(Appeal.is_open.desc(), Appeal.created_at.desc()).all()
    return render_template("admin/appeals.html", appeals=all_appeals, prefill=prefill)


@bp.route("/appeals/<int:appeal_id>")
@role_required(ROLE_ADMIN)
def appeal_detail(appeal_id):
    appeal = db.get_or_404(Appeal, appeal_id)
    return render_template("admin/appeal_detail.html", appeal=appeal,
                           compatible_groups=COMPATIBLE_DONORS[appeal.blood_group])


@bp.route("/appeals/<int:appeal_id>/close", methods=["POST"])
@role_required(ROLE_ADMIN)
def close_appeal(appeal_id):
    appeal = db.get_or_404(Appeal, appeal_id)
    appeal.is_open = not appeal.is_open
    AuditLog.record("appeal_" + ("reopened" if appeal.is_open else "closed"), f"#{appeal.id}")
    db.session.commit()
    flash(f"Appeal #{appeal.id} {'reopened' if appeal.is_open else 'closed'}.", "info")
    return _back("admin.appeals")


# ---------------------------------------------------------------- audit log
@bp.route("/audit")
@role_required(ROLE_ADMIN)
def audit_log():
    action = request.args.get("action", "")
    q = AuditLog.query
    if action:
        q = q.filter(AuditLog.action == action)
    entries = q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(300).all()
    actions = [a for (a,) in db.session.query(AuditLog.action).distinct().order_by(AuditLog.action)]
    return render_template("admin/audit.html", entries=entries, actions=actions, action=action)


# ---------------------------------------------------------------- reports
@bp.route("/reports")
@role_required(ROLE_ADMIN)
def reports():
    donors_by_group = OrderedDict((g, 0) for g in BLOOD_GROUPS)
    for g, n in db.session.query(Donor.blood_group, func.count(Donor.id)).group_by(Donor.blood_group):
        donors_by_group[g] = n

    requests_by_status = OrderedDict((s, 0) for s in REQUEST_STATUSES)
    for s, n in db.session.query(BloodRequest.status, func.count(BloodRequest.id)).group_by(BloodRequest.status):
        requests_by_status[s] = n

    appts_by_status = OrderedDict((s, 0) for s in APPOINTMENT_STATUSES)
    for s, n in db.session.query(Appointment.status, func.count(Appointment.id)).group_by(Appointment.status):
        appts_by_status[s] = n
    closed = appts_by_status[APPT_COMPLETED] + appts_by_status[APPT_NO_SHOW]
    show_rate = round(100 * appts_by_status[APPT_COMPLETED] / closed) if closed else None

    # Donations and units issued over the last 6 months
    months = []
    first = date.today().replace(day=1)
    for i in range(5, -1, -1):
        y, m = first.year, first.month - i
        while m <= 0:
            m += 12
            y -= 1
        months.append(date(y, m, 1))
    monthly = []
    for i, start in enumerate(months):
        end = months[i + 1] if i + 1 < len(months) else date(start.year + (start.month == 12), start.month % 12 + 1, 1)
        donated = (
            db.session.query(func.coalesce(func.sum(Donation.units), 0))
            .filter(Donation.donation_date >= start, Donation.donation_date < end)
            .scalar()
        )
        issued = (
            db.session.query(func.coalesce(func.sum(BloodRequest.units), 0))
            .filter(
                BloodRequest.status.in_([REQ_APPROVED, REQ_FULFILLED]),
                BloodRequest.updated_at >= start,
                BloodRequest.updated_at < end,
            )
            .scalar()
        )
        monthly.append({"label": start.strftime("%b %Y"), "donated": donated, "issued": issued})

    top_hospitals = (
        db.session.query(Hospital.name, func.count(BloodRequest.id), func.coalesce(func.sum(BloodRequest.units), 0))
        .join(BloodRequest)
        .group_by(Hospital.id)
        .order_by(func.count(BloodRequest.id).desc())
        .limit(5)
        .all()
    )

    return render_template(
        "admin/reports.html",
        inventory=BloodInventory.summary(),
        donors_by_group=donors_by_group,
        requests_by_status=requests_by_status,
        appts_by_status=appts_by_status,
        show_rate=show_rate,
        monthly=monthly,
        top_hospitals=top_hospitals,
    )


def _csv_response(filename, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response(
        buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@bp.route("/reports/export/<kind>.csv")
@role_required(ROLE_ADMIN)
def export_csv(kind):
    if kind == "donors":
        rows = [
            (d.id, d.full_name, d.blood_group, d.city, d.state or "", d.phone, d.user.email,
             "Yes" if d.is_available else "No", "Yes" if d.consent_to_contact else "No",
             d.last_donation_date or "", len(d.donations))
            for d in Donor.query.order_by(Donor.id)
        ]
        header = ["ID", "Name", "Blood group", "City", "State", "Phone", "Email", "Available", "Consent",
                  "Last donation", "Donations"]
    elif kind == "requests":
        rows = [
            (r.id, r.created_at.strftime("%Y-%m-%d %H:%M"), r.hospital.name, r.blood_group, r.units, r.urgency,
             r.status, r.patient_reference or "", r.admin_note or "")
            for r in BloodRequest.query.order_by(BloodRequest.id)
        ]
        header = ["ID", "Created", "Hospital", "Blood group", "Units", "Urgency", "Status", "Patient ref", "Admin note"]
    elif kind == "donations":
        rows = [
            (d.id, d.donation_date, d.donor.full_name, d.donor.blood_group, d.units, d.location or "", d.notes or "")
            for d in Donation.query.order_by(Donation.donation_date)
        ]
        header = ["ID", "Date", "Donor", "Blood group", "Units", "Location", "Notes"]
    elif kind == "inventory":
        rows = [
            (b.code, b.blood_group, b.component, b.units, b.bank.name if b.bank else "", b.collection_date,
             b.expiry_date, "Yes" if b.is_expired else "No", b.source or "")
            for b in BloodInventory.query.filter(BloodInventory.units > 0).order_by(BloodInventory.expiry_date)
        ]
        header = ["Bag code", "Blood group", "Component", "Units", "Branch", "Collected", "Expires", "Expired", "Source"]
    elif kind == "appointments":
        rows = [
            (a.id, a.date, a.time_slot, a.site, a.donor.full_name, a.donor.blood_group, a.status)
            for a in Appointment.query.order_by(Appointment.date, Appointment.time_slot)
        ]
        header = ["ID", "Date", "Time", "Site", "Donor", "Blood group", "Status"]
    else:
        return render_template("error.html", code=404, message="Unknown report."), 404
    AuditLog.record("data_exported", f"{kind}.csv ({len(rows)} rows)")
    db.session.commit()
    return _csv_response(f"{kind}-{date.today():%Y%m%d}.csv", header, rows)


# ---------------------------------------------------------------- monthly report (print / save as PDF)
def _month_bounds(value):
    try:
        y, m = (int(x) for x in (value or "").split("-"))
        start = date(y, m, 1)
    except (ValueError, TypeError):
        first = date.today().replace(day=1)
        start = (first - timedelta(days=1)).replace(day=1)  # default: last full month
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, end


@bp.route("/reports/monthly")
@role_required(ROLE_ADMIN)
def monthly_report():
    start, end = _month_bounds(request.args.get("month"))
    donations_q = Donation.query.filter(Donation.donation_date >= start, Donation.donation_date < end)
    donations_list = donations_q.all()
    collected = OrderedDict((g, 0) for g in BLOOD_GROUPS)
    for d in donations_list:
        collected[d.donor.blood_group] += d.units
    requests_q = BloodRequest.query.filter(BloodRequest.created_at >= start, BloodRequest.created_at < end)
    reqs = requests_q.all()
    by_status = OrderedDict((s, 0) for s in REQUEST_STATUSES)
    for r in reqs:
        by_status[r.status] += 1
    issued = OrderedDict((c, 0) for c in COMPONENTS)
    for i in Issue.query.filter(Issue.created_at >= start, Issue.created_at < end):
        issued[i.batch.component] = issued.get(i.batch.component, 0) + i.units
    appts = Appointment.query.filter(Appointment.date >= start, Appointment.date < end).all()
    appt_counts = OrderedDict((s, sum(1 for a in appts if a.status == s)) for s in APPOINTMENT_STATUSES)
    appeals_list = Appeal.query.filter(Appeal.created_at >= start, Appeal.created_at < end).all()
    new_donors = Donor.query.filter(Donor.created_at >= start, Donor.created_at < end).count()
    hospitals_rows = OrderedDict()
    for r in reqs:
        row = hospitals_rows.setdefault(r.hospital.name, {"requests": 0, "units": 0, "approved": 0})
        row["requests"] += 1
        row["units"] += r.units
        row["approved"] += r.status in (REQ_APPROVED, REQ_FULFILLED)
    months = []
    m = date.today().replace(day=1)
    for _ in range(12):
        months.append(m)
        m = (m - timedelta(days=1)).replace(day=1)
    decided = by_status[REQ_APPROVED] + by_status[REQ_FULFILLED] + by_status[REQ_REJECTED]
    return render_template(
        "admin/monthly_report.html",
        start=start, end=end, last_day=end - timedelta(days=1), months=months,
        donations=donations_list, collected=collected, requests=reqs, by_status=by_status, issued=issued,
        appt_counts=appt_counts, appeals=appeals_list, new_donors=new_donors, hospitals_rows=hospitals_rows,
        approval_rate=round(100 * (by_status[REQ_APPROVED] + by_status[REQ_FULFILLED]) / decided) if decided else None,
        stock=BloodInventory.matrix(),
    )


# ---------------------------------------------------------------- branches & transfers
@bp.route("/banks", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def banks():
    if request.method == "POST":
        f = request.form
        name, city = f.get("name", "").strip(), f.get("city", "").strip()
        if not name or not city:
            flash("Branch name and city are required.", "danger")
        elif BloodBank.query.filter(func.lower(BloodBank.name) == name.lower()).first():
            flash("A branch with that name already exists.", "danger")
        else:
            db.session.add(BloodBank(name=name, city=city, address=f.get("address", "").strip() or None,
                                     phone=f.get("phone", "").strip() or None))
            AuditLog.record("branch_added", f"{name} ({city})")
            db.session.commit()
            flash(f"Branch {name} added." + ("" if city_coords(city) else
                  " Its city is not on the map list yet, so it won't appear on the map."), "success")
        return redirect(url_for("admin.banks"))
    all_banks = BloodBank.query.order_by(BloodBank.is_main.desc(), BloodBank.name).all()
    stock = {b.id: BloodInventory.matrix(b.id) for b in all_banks}
    totals = {b.id: sum(sum(g.values()) for g in stock[b.id].values()) for b in all_banks}
    return render_template("admin/banks.html", banks=all_banks, stock=stock, totals=totals)


@bp.route("/transfers", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def transfers():
    all_banks = BloodBank.query.order_by(BloodBank.is_main.desc(), BloodBank.name).all()
    if request.method == "POST":
        f = request.form
        src = db.session.get(BloodBank, f.get("from_bank_id", type=int) or 0)
        dst = db.session.get(BloodBank, f.get("to_bank_id", type=int) or 0)
        group, component = f.get("blood_group"), f.get("component")
        units = parse_positive_int(f.get("units"), maximum=500)
        error = None
        if not src or not dst or src.id == dst.id:
            error = "Choose two different branches."
        elif group not in BLOOD_GROUPS or component not in COMPONENTS or units is None:
            error = "Choose a blood group, component and number of units."
        else:
            available = BloodInventory.units_available(group, component, src.id)
            if available < units:
                error = f"{src.name} only has {available} usable unit(s) of {group} {component.lower()}."
        if error:
            flash(error, "danger")
            return redirect(url_for("admin.transfers"))
        # Move units batch by batch (earliest expiry first), keeping each bag's expiry and history
        for batch, take in BloodInventory.deduct(group, units, component, bank_id=src.id):
            db.session.add(BloodInventory(
                blood_group=group, component=component, units=take, collection_date=batch.collection_date,
                expiry_date=batch.expiry_date, source=f"Transfer from {src.name}", bank=dst, parent=batch,
                donation_id=None,
            ))
        db.session.add(Transfer(from_bank=src, to_bank=dst, blood_group=group, component=component, units=units,
                                note=f.get("note", "").strip() or None))
        AuditLog.record("stock_transferred", f"{units} x {group} {component} from {src.name} to {dst.name}")
        db.session.commit()
        flash(f"Moved {units} unit(s) of {group} {component.lower()} from {src.name} to {dst.name}.", "success")
        return redirect(url_for("admin.transfers"))
    history = Transfer.query.order_by(Transfer.created_at.desc()).limit(100).all()
    return render_template("admin/transfers.html", banks=all_banks, history=history,
                           stock={b.id: BloodInventory.matrix(b.id) for b in all_banks})


# ---------------------------------------------------------------- QR labels & traceability
def _qr_svg(data, scale=4):
    import segno

    return segno.make(data, error="m").svg_inline(scale=scale, dark="#000", light="#fff")


@bp.route("/inventory/<int:batch_id>/label")
@role_required(ROLE_ADMIN)
def batch_label(batch_id):
    batch = db.get_or_404(BloodInventory, batch_id)
    trace_url = (current_app.config.get("SITE_URL") or request.host_url.rstrip("/")) + \
        url_for("admin.trace", code=batch.code)
    return render_template("admin/label.html", batch=batch, qr=_qr_svg(trace_url), trace_url=trace_url)


@bp.route("/trace")
@role_required(ROLE_ADMIN)
def trace():
    code = request.args.get("code", "").strip()
    batch = None
    if code:
        batch_id = BloodInventory.id_from_code(code)
        batch = db.session.get(BloodInventory, batch_id) if batch_id else None
        if batch:
            AuditLog.record("bag_traced", batch.code)
            db.session.commit()
        else:
            flash(f"No bag found with code '{code}'.", "warning")
    chain = []
    if batch:
        b = batch
        while b is not None:
            chain.append(b)
            b = b.parent
        chain.reverse()  # origin first
    descendants = []
    if batch:
        stack = list(batch.children)
        while stack:
            c = stack.pop()
            descendants.append(c)
            stack.extend(c.children)
    return render_template("admin/trace.html", code=code, batch=batch, chain=chain, descendants=descendants)


# ---------------------------------------------------------------- email outbox
@bp.route("/emails")
@role_required(ROLE_ADMIN)
def emails():
    from .mailer import email_configured

    rows = EmailLog.query.order_by(EmailLog.created_at.desc(), EmailLog.id.desc()).limit(200).all()
    return render_template("admin/emails.html", rows=rows, configured=email_configured())
