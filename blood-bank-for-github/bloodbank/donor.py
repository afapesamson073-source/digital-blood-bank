from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .models import (
    APPOINTMENT_SLOTS,
    APPT_BOOKED,
    APPT_CANCELLED,
    BOOKING_WINDOW_DAYS,
    DONATION_SITES,
    ROLE_DONOR,
    SLOT_CAPACITY,
    Appeal,
    AppealResponse,
    Appointment,
    Donation,
    Notification,
    db,
)
from .utils import parse_date, role_required

bp = Blueprint("donor", __name__)


def _open_appeals_for(donor):
    return [a for a in Appeal.query.filter_by(is_open=True).order_by(Appeal.created_at.desc()) if a.matches(donor)]


@bp.route("/")
@role_required(ROLE_DONOR)
def dashboard():
    donor = current_user.donor
    total_units = sum(d.units for d in donor.donations)
    return render_template(
        "donor/dashboard.html",
        donor=donor,
        total_units=total_units,
        appeals=_open_appeals_for(donor),
        appointment=donor.upcoming_appointment,
    )


@bp.route("/availability", methods=["POST"])
@role_required(ROLE_DONOR)
def toggle_availability():
    donor = current_user.donor
    donor.is_available = not donor.is_available
    db.session.commit()
    flash("You are now marked as " + ("available" if donor.is_available else "unavailable") + " to donate.", "success")
    return redirect(url_for("donor.dashboard"))


@bp.route("/profile", methods=["GET", "POST"])
@role_required(ROLE_DONOR)
def profile():
    donor = current_user.donor
    if request.method == "POST":
        f = request.form
        full_name = f.get("full_name", "").strip()
        phone = f.get("phone", "").strip()
        city = f.get("city", "").strip()
        if not (full_name and phone and city):
            flash("Name, phone and city are required.", "danger")
            return render_template("donor/profile.html", donor=donor)
        donor.full_name = full_name
        donor.phone = phone
        donor.city = city
        donor.state = f.get("state", "").strip() or None
        donor.gender = f.get("gender") or None
        donor.consent_to_contact = bool(f.get("consent_to_contact"))
        donor.is_available = bool(f.get("is_available"))
        donor.email_alerts = bool(f.get("email_alerts"))
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("donor.dashboard"))
    return render_template("donor/profile.html", donor=donor)


@bp.route("/history")
@role_required(ROLE_DONOR)
def history():
    return render_template("donor/history.html", donor=current_user.donor)


@bp.route("/donations/<int:donation_id>/certificate")
@role_required(ROLE_DONOR)
def certificate(donation_id):
    donation = db.get_or_404(Donation, donation_id)
    if donation.donor_id != current_user.donor.id:
        abort(403)
    number = sorted(current_user.donor.donations, key=lambda d: (d.donation_date, d.id)).index(donation) + 1
    return render_template("donor/certificate.html", donation=donation, donor=current_user.donor, number=number)


# ------------------------------------------------------------------ appointments
@bp.route("/appointments", methods=["GET", "POST"])
@role_required(ROLE_DONOR)
def appointments():
    donor = current_user.donor
    earliest = max(date.today() + timedelta(days=1), donor.next_eligible_date or date.min)
    latest = date.today() + timedelta(days=BOOKING_WINDOW_DAYS)

    if request.method == "POST":
        f = request.form
        day = parse_date(f.get("date"))
        slot, site = f.get("time_slot"), f.get("site")
        appeal = db.session.get(Appeal, request.form.get("appeal_id", type=int) or 0)
        error = None
        if donor.upcoming_appointment:
            error = "You already have an upcoming appointment. Cancel it first to choose another time."
        elif not day or slot not in APPOINTMENT_SLOTS or site not in DONATION_SITES:
            error = "Choose a date, time and location."
        elif day < earliest:
            error = f"The earliest date you can book is {earliest:%d %b %Y}."
        elif day > latest:
            error = f"Appointments can be booked up to {BOOKING_WINDOW_DAYS} days ahead."
        elif day.weekday() == 6:
            error = "The blood bank is closed on Sundays."
        elif Appointment.booked_count(day, slot, site) >= SLOT_CAPACITY:
            error = "That time slot is full. Please choose another time."
        if error:
            flash(error, "danger")
        else:
            appt = Appointment(donor=donor, date=day, time_slot=slot, site=site,
                               appeal=appeal if appeal and appeal.is_open else None)
            db.session.add(appt)
            Notification.to_admins(
                f"{donor.full_name} ({donor.blood_group}) booked a donation for {day:%d %b} at {slot}, {site}.",
                url_for("admin.appointments"),
            )
            Notification.send(
                current_user, f"Your donation is booked for {day:%A %d %B %Y} at {slot}, {site}. "
                "Please eat beforehand and bring a photo ID.", url_for("donor.appointments"), "success",
                email_subject="Your blood donation appointment",
            )
            db.session.commit()
            flash(f"Booked for {day:%A %d %B} at {slot}, {site}. Please bring a photo ID and eat beforehand.", "success")
            return redirect(url_for("donor.appointments"))

    return render_template(
        "donor/appointments.html",
        donor=donor,
        slots=APPOINTMENT_SLOTS,
        sites=DONATION_SITES,
        earliest=earliest,
        latest=latest,
        appeal_id=request.args.get("appeal_id", type=int),
    )


@bp.route("/appointments/<int:appt_id>/cancel", methods=["POST"])
@role_required(ROLE_DONOR)
def cancel_appointment(appt_id):
    appt = db.get_or_404(Appointment, appt_id)
    if appt.donor_id != current_user.donor.id:
        abort(403)
    if appt.status != APPT_BOOKED:
        flash("Only booked appointments can be cancelled.", "warning")
    else:
        appt.status = APPT_CANCELLED
        Notification.to_admins(f"{appt.donor.full_name} cancelled their appointment on {appt.date:%d %b} at {appt.time_slot}.",
                               url_for("admin.appointments"))
        db.session.commit()
        flash("Appointment cancelled.", "info")
    return redirect(url_for("donor.appointments"))


# ------------------------------------------------------------------ appeals
@bp.route("/appeals/<int:appeal_id>/respond", methods=["POST"])
@role_required(ROLE_DONOR)
def respond_appeal(appeal_id):
    donor = current_user.donor
    appeal = db.get_or_404(Appeal, appeal_id)
    answer = request.form.get("response")
    if not appeal.is_open or not appeal.matches(donor) or answer not in ("Yes", "No"):
        flash("This appeal is no longer open to you.", "warning")
        return redirect(url_for("donor.dashboard"))
    resp = appeal.response_of(donor)
    if resp:
        resp.response = answer
    else:
        db.session.add(AppealResponse(appeal=appeal, donor=donor, response=answer))
    if answer == "Yes":
        Notification.to_admins(
            f"{donor.full_name} ({donor.blood_group}, {donor.city}) can donate for appeal #{appeal.id}.",
            url_for("admin.appeal_detail", appeal_id=appeal.id), "success",
        )
    db.session.commit()
    if answer == "Yes":
        if donor.upcoming_appointment:
            flash("Thank you! The blood bank has been told you can help. You already have an appointment booked.", "success")
            return redirect(url_for("donor.dashboard"))
        flash("Thank you! Please book a time to come in.", "success")
        return redirect(url_for("donor.appointments", appeal_id=appeal.id))
    flash("Thanks for letting us know.", "info")
    return redirect(url_for("donor.dashboard"))
