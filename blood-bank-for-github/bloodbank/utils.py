from datetime import datetime
from functools import wraps

from flask import abort, flash, redirect, url_for
from flask_login import current_user, login_required


def role_required(*roles):
    """Restrict a view to logged-in users with one of the given roles."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def verified_hospital_required(view):
    """Hospitals must be verified by the administrator before accessing donor data or requesting blood."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.hospital or not current_user.hospital.is_verified:
            flash("Your hospital account is awaiting verification by the blood bank administrator.", "warning")
            return redirect(url_for("hospital.dashboard"))
        return view(*args, **kwargs)

    return wrapped


def pro_required(feature):
    """Hospital features that need the Pro plan. Administrators always have access.
    Free hospitals see an upgrade page instead of an error."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            from flask import render_template

            from .models import ROLE_HOSPITAL

            if current_user.is_authenticated and current_user.role == ROLE_HOSPITAL:
                h = current_user.hospital
                if not h or not h.is_pro:
                    return render_template("hospital/pro_locked.html", feature=feature, hospital=h), 402
            return view(*args, **kwargs)

        return wrapped

    return decorator


def parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_positive_int(value, maximum=100):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= maximum else None
