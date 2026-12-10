import csv
import io
from datetime import date

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import billing as plans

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
    Payment,
    db,
)
from .utils import parse_date, parse_positive_int, pro_required, role_required, verified_hospital_required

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
        left = current_user.hospital.free_requests_left(current_app.config["FREE_REQUESTS_PER_MONTH"])
        if urgency != "Emergency" and left == 0 and not errors:
            errors.append("Your Free plan's routine and urgent requests for this month are used up. "
                          "Emergency requests are always allowed. Upgrade to Pro for unlimited requests.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("hospital/new_request.html", form=f, urgency_levels=URGENCY_LEVELS,
                                   component_help=COMPONENT_HELP, left=left)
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
        left=current_user.hospital.free_requests_left(current_app.config["FREE_REQUESTS_PER_MONTH"]),
    )


@bp.route("/requests/export.csv")
@role_required(ROLE_HOSPITAL)
@pro_required("Export your request history")
def export_requests():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Request", "Submitted", "Blood group", "Component", "Units", "Urgency", "Patient ref",
                "Required by", "Status", "Blood bank note"])
    for r in current_user.hospital.requests:
        w.writerow([r.id, f"{r.created_at:%Y-%m-%d %H:%M}", r.blood_group, r.component, r.units, r.urgency,
                    r.patient_reference or "", r.required_by or "", r.status, r.admin_note or ""])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=my-blood-requests.csv"})


# ---------------------------------------------------------------- plan & billing
@bp.route("/billing")
@role_required(ROLE_HOSPITAL)
def billing():
    h = current_user.hospital
    return render_template("hospital/billing.html", hospital=h, online=plans.paystack_configured(),
                           limit=current_app.config["FREE_REQUESTS_PER_MONTH"],
                           left=h.free_requests_left(current_app.config["FREE_REQUESTS_PER_MONTH"]),
                           monthly=plans.price("monthly"), yearly=plans.price("yearly"),
                           bank_details=current_app.config.get("BANK_TRANSFER_DETAILS"))



@bp.route("/billing/upgrade", methods=["POST"])
@role_required(ROLE_HOSPITAL)
def upgrade():
    h = current_user.hospital
    period = request.form.get("period")
    if period not in ("monthly", "yearly"):
        flash("Choose monthly or yearly.", "danger")
        return redirect(url_for("hospital.billing"))
    if plans.paystack_configured():
        p = plans.new_payment(h, period, "paystack")
        db.session.commit()
        url, error = plans.start_checkout(p, url_for("hospital.billing_callback", _external=True))
        if url:
            return redirect(url)
        p.status = "Failed"
        db.session.commit()
        flash(f"Online payment is unavailable right now ({error}). You can pay by bank transfer instead.", "warning")
        return redirect(url_for("hospital.billing"))
    # No online payments: record a bank-transfer request for the administrator to confirm
    pending = next((p for p in h.payments if p.status == "Pending" and p.method == "transfer"), None)
    if pending:
        flash(f"Your request is already with the blood bank. Pay ₦{pending.amount_ngn:,} by bank transfer using "
              f"reference {pending.reference}; the blood bank will activate Pro when it arrives.", "info")
        return redirect(url_for("hospital.billing"))
    p = plans.new_payment(h, period, "transfer")
    Notification.to_admins(f"{h.name} wants {period} Pro (₦{p.amount_ngn:,}) by bank transfer. Reference {p.reference}.",
                           url_for("admin.payments"), "info")
    AuditLog.record("plan_requested", f"{h.name}: {period} Pro by bank transfer, ref {p.reference}")
    db.session.commit()
    flash(f"Request sent. Pay ₦{p.amount_ngn:,} by bank transfer using reference {p.reference}; "
          "the blood bank will activate Pro when it arrives.", "success")
    return redirect(url_for("hospital.billing"))


@bp.route("/billing/callback")
@role_required(ROLE_HOSPITAL)
def billing_callback():
    ref = request.args.get("reference") or request.args.get("trxref") or ""
    p = Payment.query.filter_by(reference=ref, hospital_id=current_user.hospital.id).first()
    if not p:
        flash("We could not find that payment.", "danger")
        return redirect(url_for("hospital.billing"))
    ok, message = plans.verify_and_activate(p)
    flash(message, "success" if ok else "warning")
    return redirect(url_for("hospital.billing"))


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
