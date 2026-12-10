from urllib.parse import urlparse

from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .models import (
    BLOOD_GROUPS,
    COMPATIBLE_DONORS,
    COMPONENT_HELP,
    COMPONENT_NAMES,
    COMPONENTS,
    ROLE_ADMIN,
    ROLE_DONOR,
    ROLE_HOSPITAL,
    BloodBank,
    BloodInventory,
    Donor,
    Hospital,
    Notification,
    User,
    city_coords,
    compatible_groups,
    db,
)

from .utils import pro_required  # noqa: E402

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    matrix = BloodInventory.matrix()
    summary = matrix["Whole Blood"]
    stats = {
        "donors": Donor.query.count(),
        "available_donors": Donor.query.filter_by(is_available=True).count(),
        "hospitals": Hospital.query.filter_by(is_verified=True).count(),
        "units": sum(sum(g.values()) for g in matrix.values()),
        "branches": BloodBank.query.count(),
    }
    other = {c: sum(matrix[c].values()) for c in COMPONENT_NAMES if c != "Whole Blood"}
    return render_template("index.html", stats=stats, inventory=summary, other_components=other)


@bp.route("/dashboard")
def dashboard():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))
    target = {
        ROLE_DONOR: "donor.dashboard",
        ROLE_HOSPITAL: "hospital.dashboard",
        ROLE_ADMIN: "admin.dashboard",
    }[current_user.role]
    return redirect(url_for(target))


# ------------------------------------------------------------------ public information pages
@bp.route("/eligibility")
def eligibility():
    return render_template("eligibility.html")


@bp.route("/compatibility")
def compatibility():
    # donor group -> recipient groups it can give to
    can_give_to = {g: [r for r in BLOOD_GROUPS if g in COMPATIBLE_DONORS[r]] for g in BLOOD_GROUPS}
    plasma = {r: compatible_groups(r, "Plasma") for r in BLOOD_GROUPS}
    return render_template("compatibility.html", compatible=COMPATIBLE_DONORS, can_give_to=can_give_to,
                           plasma=plasma, components=COMPONENTS, component_help=COMPONENT_HELP)


@bp.route("/pricing")
def pricing():
    from flask import current_app

    cfg = current_app.config
    return render_template("pricing.html", monthly=cfg["PRO_MONTHLY_NGN"], yearly=cfg["PRO_YEARLY_NGN"],
                           limit=cfg["FREE_REQUESTS_PER_MONTH"])


@bp.route("/map")
@login_required
@pro_required("Live donor map")
def donor_map():
    """Map of available donors per city (counts only, never individuals), branches and hospitals."""
    if current_user.role not in (ROLE_ADMIN, ROLE_HOSPITAL):
        abort(403)
    group = request.args.get("blood_group", "")
    cities = {}
    q = Donor.query.join(Donor.user).filter(User.is_active_account.is_(True), Donor.is_available.is_(True))
    for d in q:
        c = city_coords(d.city)
        if not c or not d.is_eligible:
            continue
        key = d.city.strip().title()
        entry = cities.setdefault(key, {"name": key, "lat": c[0], "lng": c[1], "total": 0, "match": 0,
                                        "groups": {g: 0 for g in BLOOD_GROUPS}})
        entry["total"] += 1
        entry["groups"][d.blood_group] += 1
        if group in BLOOD_GROUPS and d.blood_group in COMPATIBLE_DONORS[group]:
            entry["match"] += 1
    banks = []
    for b in BloodBank.query.all():
        if b.coords:
            s = BloodInventory.summary(bank_id=b.id)
            banks.append({"name": b.name, "lat": b.coords[0], "lng": b.coords[1], "units": sum(s.values()),
                          "stock": s, "main": b.is_main})
    hospitals = [{"name": h.name, "lat": h.coords[0], "lng": h.coords[1], "me": h.user_id == current_user.id}
                 for h in Hospital.query.filter_by(is_verified=True) if h.coords]
    unmapped = sorted({d.city.strip().title() for d in Donor.query if not city_coords(d.city)})
    return render_template("map.html", cities=list(cities.values()), banks=banks, hospitals=hospitals,
                           group=group, unmapped=unmapped)


# ------------------------------------------------------------------ notifications
@bp.route("/notifications")
@login_required
def notifications():
    items = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(100)
        .all()
    )
    html = render_template("notifications.html", items=items)
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return html


@bp.route("/notifications/<int:note_id>")
@login_required
def open_notification(note_id):
    note = db.get_or_404(Notification, note_id)
    if note.user_id != current_user.id:
        abort(403)
    note.is_read = True
    db.session.commit()
    link = note.link or ""
    if link.startswith("/") and not urlparse(link).netloc:
        return redirect(link)
    return redirect(url_for("main.notifications"))


@bp.route("/notifications/read-all", methods=["POST"])
@login_required
def read_all_notifications():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return redirect(url_for("main.notifications"))


# ------------------------------------------------------------------ errors
@bp.app_errorhandler(403)
def forbidden(e):
    return render_template("error.html", code=403, message="You do not have permission to view this page."), 403


@bp.app_errorhandler(404)
def not_found(e):
    return render_template("error.html", code=404, message="The page you requested was not found."), 404


@bp.app_errorhandler(400)
def bad_request(e):
    return render_template("error.html", code=400, message=getattr(e, "description", "Bad request.")), 400
