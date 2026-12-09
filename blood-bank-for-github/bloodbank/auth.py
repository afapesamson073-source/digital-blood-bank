import re
from urllib.parse import urlparse

from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from .models import BLOOD_GROUPS, ROLE_DONOR, ROLE_HOSPITAL, AuditLog, Donor, Hospital, Notification, User, db, utcnow
from .utils import parse_date

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_account(form):
    errors = []
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    if not EMAIL_RE.match(email):
        errors.append("Enter a valid email address.")
    elif User.query.filter_by(email=email).first():
        errors.append("An account with that email already exists.")
    if len(password) < 8:
        errors.append("Password must be at least 8 characters.")
    if password != form.get("confirm_password", ""):
        errors.append("Passwords do not match.")
    return email, password, errors


# Brute-force protection: after MAX_FAILED_LOGINS wrong passwords for one email within
# LOCKOUT_MINUTES, further attempts are refused until the window passes.
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
FAILED_LOGINS = {}  # email -> [datetime of each failure]


def _recent_failures(email):
    cutoff = utcnow() - timedelta(minutes=LOCKOUT_MINUTES)
    recent = [t for t in FAILED_LOGINS.get(email, []) if t > cutoff]
    FAILED_LOGINS[email] = recent
    return recent


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if len(_recent_failures(email)) >= MAX_FAILED_LOGINS:
            flash(f"Too many failed attempts. Please wait {LOCKOUT_MINUTES} minutes and try again.", "danger")
            return render_template("auth/login.html", email=email), 429
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(request.form.get("password", "")):
            if not user.is_active_account:
                flash("This account has been deactivated. Contact the blood bank administrator.", "danger")
                return render_template("auth/login.html", email=email)
            FAILED_LOGINS.pop(email, None)
            login_user(user, remember=bool(request.form.get("remember")))
            AuditLog.record("login", user=user)
            db.session.commit()
            nxt = request.args.get("next")
            if nxt and urlparse(nxt).netloc == "" and nxt.startswith("/"):
                return redirect(nxt)
            return redirect(url_for("main.dashboard"))
        FAILED_LOGINS.setdefault(email, []).append(utcnow())
        AuditLog.record("login_failed", f"email={email}")
        db.session.commit()
        left = MAX_FAILED_LOGINS - len(_recent_failures(email))
        flash("Invalid email or password." + (f" {left} attempt(s) left." if left <= 2 else ""), "danger")
        return render_template("auth/login.html", email=email)
    return render_template("auth/login.html")


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("main.index"))


@bp.route("/register/donor", methods=["GET", "POST"])
def register_donor():
    if request.method == "POST":
        f = request.form
        email, password, errors = _validate_account(f)
        full_name = f.get("full_name", "").strip()
        blood_group = f.get("blood_group")
        phone = f.get("phone", "").strip()
        city = f.get("city", "").strip()
        dob = parse_date(f.get("date_of_birth"))
        if not full_name:
            errors.append("Full name is required.")
        if blood_group not in BLOOD_GROUPS:
            errors.append("Select a valid blood group.")
        if not phone:
            errors.append("Phone number is required.")
        if not city:
            errors.append("City is required.")
        if not f.get("eligibility_ack"):
            errors.append("Please confirm the donor eligibility statement.")
        if dob:
            from datetime import date

            age = (date.today() - dob).days // 365
            if age < 18 or age > 65:
                errors.append("Donors must be between 18 and 65 years old.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("auth/register_donor.html", form=f)

        user = User(email=email, role=ROLE_DONOR)
        user.set_password(password)
        user.donor = Donor(
            full_name=full_name,
            blood_group=blood_group,
            gender=f.get("gender") or None,
            date_of_birth=dob,
            phone=phone,
            city=city,
            state=f.get("state", "").strip() or None,
            is_available=True,
            consent_to_contact=bool(f.get("consent_to_contact")),
        )
        db.session.add(user)
        db.session.commit()
        login_user(user)
        flash("Welcome! Your donor profile has been created.", "success")
        return redirect(url_for("donor.dashboard"))
    return render_template("auth/register_donor.html", form={})


@bp.route("/register/hospital", methods=["GET", "POST"])
def register_hospital():
    if request.method == "POST":
        f = request.form
        email, password, errors = _validate_account(f)
        name = f.get("name", "").strip()
        reg = f.get("registration_number", "").strip()
        phone = f.get("phone", "").strip()
        city = f.get("city", "").strip()
        if not name:
            errors.append("Hospital name is required.")
        if not reg:
            errors.append("Registration number is required.")
        elif Hospital.query.filter_by(registration_number=reg).first():
            errors.append("A hospital with that registration number is already registered.")
        if not phone:
            errors.append("Phone number is required.")
        if not city:
            errors.append("City is required.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("auth/register_hospital.html", form=f)

        user = User(email=email, role=ROLE_HOSPITAL)
        user.set_password(password)
        user.hospital = Hospital(
            name=name,
            registration_number=reg,
            phone=phone,
            address=f.get("address", "").strip() or None,
            city=city,
            state=f.get("state", "").strip() or None,
        )
        db.session.add(user)
        Notification.to_admins(f"New hospital registered: {name} ({city}) is awaiting verification.",
                               url_for("admin.hospitals"), "warning")
        db.session.commit()
        login_user(user)
        flash("Hospital account created. An administrator will verify it before you can search donors or request blood.", "info")
        return redirect(url_for("hospital.dashboard"))
    return render_template("auth/register_hospital.html", form={})


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        f = request.form
        if not current_user.check_password(f.get("current_password", "")):
            flash("Current password is incorrect.", "danger")
        elif len(f.get("new_password", "")) < 8:
            flash("New password must be at least 8 characters.", "danger")
        elif f.get("new_password") != f.get("confirm_password"):
            flash("New passwords do not match.", "danger")
        else:
            current_user.set_password(f["new_password"])
            db.session.commit()
            flash("Password updated.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("auth/change_password.html")
