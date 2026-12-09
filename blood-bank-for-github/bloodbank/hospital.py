from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .models import (
    BLOOD_GROUPS,
    COMPATIBLE_DONORS,
    REQ_CANCELLED,
    REQ_PENDING,
    ROLE_HOSPITAL,
    URGENCY_LEVELS,
    COMPONENT_HELP,
    COMPONENTS,
    DEFAULT_COMPONENT,
    compatible_groups,
    distance_km,
    AuditLog,
    BloodInventory,
    BloodRequest,
    Donor,
    Notification,
    db,
)
from .utils import parse_date, parse_positive_int, role_required, verified_hospital_required

bp = Blueprint("hospital", __name__)


@bp.route("/")
@role_required(ROLE_HOSPITAL)
def dashboard():
    hospital = current_user.hospital
    counts = {}
    for r in hospital.requests:
        counts[r.status] = counts.get(r.status, 0) + 1
    return render_template(
        "hospital/dashboard.html",
        hospital=hospital,
        counts=counts,
        inventory=BloodInventory.summary(),
        recent=hospital.requests[:5],
    )


@bp.route("/donors")
@role_required(ROLE_HOSPITAL)
@verified_hospital_required
def search_donors():
    group = request.args.get("blood_group", "")
    city = request.args.get("city", "").strip()
    include_compatible = bool(request.args.get("compatible"))
    only_available = request.args.get("available", "1") == "1"
    sort = request.args.get("sort", "distance")
    searched = bool(group or city)
    here = current_user.hospital.coords

    donors = []
    if searched:
        q = Donor.query.join(Donor.user).filter_by(is_active_account=True)
        if group in BLOOD_GROUPS:
            groups = COMPATIBLE_DONORS[group] if include_compatible else [group]
            q = q.filter(Donor.blood_group.in_(groups))
        if city:
            q = q.filter(Donor.city.ilike(f"%{city}%"))
        if only_available:
            q = q.filter(Donor.is_available.is_(True))
        donors = q.order_by(Donor.city, Donor.full_name).limit(200).all()
        if only_available:
            donors = [d for d in donors if d.is_eligible]
        for d in donors:
            d.distance = distance_km(here, d.coords)
        if sort == "distance":
            donors.sort(key=lambda d: (d.distance is None, d.distance or 0, d.full_name))
        AuditLog.record(
            "donor_search",
            f"group={group or 'any'}{' +compatible' if include_compatible else ''} city={city or 'any'}: "
            f"{len(donors)} result(s), {sum(1 for d in donors if d.consent_to_contact)} phone number(s) shown",
        )
        db.session.commit()

    return render_template(
        "hospital/search_donors.html",
        donors=donors,
        searched=searched,
        group=group,
        city=city,
        include_compatible=include_compatible,
        only_available=only_available,
        sort=sort,
        has_location=here is not None,
    )


@bp.route("/inventory")
@role_required(ROLE_HOSPITAL)
def inventory():
    group = request.args.get("blood_group", "")
    component = request.args.get("component") if request.args.get("component") in COMPONENTS else DEFAULT_COMPONENT
    matrix = BloodInventory.matrix()
    compatible = None
    if group in BLOOD_GROUPS:
        compatible = [(g, matrix[component][g]) for g in compatible_groups(group, component)]
    return render_template("hospital/inventory.html", matrix=matrix, group=group, component=component,
                           compatible=compatible, component_help=COMPONENT_HELP)


@bp.route("/requests")
@role_required(ROLE_HOSPITAL)
def requests():
    return render_template("hospital/requests.html", requests=current_user.hospital.requests)


@bp.route("/requests/new", methods=["GET", "POST"])
@role_required(ROLE_HOSPITAL)
@verified_hospital_required
def new_request():
    if request.method == "POST":
        f = request.form
        group = f.get("blood_group")
        units = parse_positive_int(f.get("units"), maximum=50)
        urgency = f.get("urgency")
        component = f.get("component", DEFAULT_COMPONENT)
        errors = []
        if component not in COMPONENTS:
            errors.append("Select a blood component.")
        if group not in BLOOD_GROUPS:
            errors.append("Select a valid blood group.")
        if units is None:
            errors.append("Units must be a whole number between 1 and 50.")
        if urgency not in URGENCY_LEVELS:
            errors.append("Select an urgency level.")
        required_by = parse_date(f.get("required_by"))
        if required_by and required_by < date.today():
            errors.append("'Required by' cannot be in the past.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("hospital/new_request.html", form=f, urgency_levels=URGENCY_LEVELS,
                                   component_help=COMPONENT_HELP)
        req = BloodRequest(
            hospital=current_user.hospital,
            blood_group=group,
            component=component,
            units=units,
            urgency=urgency,
            patient_reference=f.get("patient_reference", "").strip() or None,
            reason=f.get("reason", "").strip() or None,
            required_by=required_by,
        )
        db.session.add(req)
        db.session.flush()
        stock = BloodInventory.units_available(group, component)
        what = f"{group} {component.lower()}"
        Notification.to_admins(
            f"{urgency} request #{req.id} from {current_user.hospital.name}: {units} unit(s) of {what} "
            f"({stock} in stock).",
            url_for("admin.requests", status="Pending"),
            "danger" if urgency == "Emergency" or stock < units else "info",
            email_subject=f"{urgency} blood request #{req.id}" if urgency == "Emergency" else None,
        )
        db.session.commit()
        flash(f"Request #{req.id} submitted for {units} unit(s) of {what}.", "success")
        return redirect(url_for("hospital.requests"))
    return render_template(
        "hospital/new_request.html",
        form={"blood_group": request.args.get("blood_group", ""),
              "component": request.args.get("component", DEFAULT_COMPONENT)},
        urgency_levels=URGENCY_LEVELS,
        component_help=COMPONENT_HELP,
    )


@bp.route("/requests/<int:req_id>/cancel", methods=["POST"])
@role_required(ROLE_HOSPITAL)
def cancel_request(req_id):
    req = db.get_or_404(BloodRequest, req_id)
    if req.hospital_id != current_user.hospital.id:
        return render_template("error.html", code=403, message="Not your request."), 403
    if req.status != REQ_PENDING:
        flash("Only pending requests can be cancelled.", "warning")
    else:
        req.status = REQ_CANCELLED
        db.session.commit()
        flash(f"Request #{req.id} cancelled.", "info")
    return redirect(url_for("hospital.requests"))
