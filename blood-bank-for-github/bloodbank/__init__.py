import os
import secrets
from datetime import date, datetime

import click
from flask import Flask, abort, request, session
from flask_login import LoginManager

from config import Config
from .models import BLOOD_GROUPS, ROLE_ADMIN, User, db, utcnow

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message_category = "warning"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def _csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def _auto_migrate():
    """Add any new columns to tables created by an older version (SQLite ALTER TABLE ADD COLUMN)."""
    from sqlalchemy import inspect, text

    insp = inspect(db.engine)
    for table in db.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(db.engine.dialect)}'
            if col.default is not None and getattr(col.default, "is_scalar", False):
                v = col.default.arg
                ddl += " DEFAULT " + (str(int(v)) if isinstance(v, bool) else
                                      "'" + str(v).replace("'", "''") + "'" if isinstance(v, str) else str(v))
            with db.engine.begin() as conn:
                conn.execute(text(ddl))


def _ensure_defaults():
    """Make sure there is a main blood bank and that all stock belongs to a branch."""
    from .models import BloodBank, BloodInventory

    main = BloodBank.main()
    if main is None:
        main = BloodBank(name="Central Blood Bank", city="Lagos", is_main=True)
        db.session.add(main)
        db.session.flush()
    BloodInventory.query.filter(BloodInventory.bank_id.is_(None)).update({"bank_id": main.id})
    db.session.commit()


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)
    os.makedirs(app.instance_path, exist_ok=True)
    if app.config.get("BEHIND_PROXY"):
        # Hosting proxies (Render) end HTTPS for us; trust their headers so payment return links use https
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)

    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .donor import bp as donor_bp
    from .hospital import bp as hospital_bp
    from .main import bp as main_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(donor_bp, url_prefix="/donor")
    app.register_blueprint(hospital_bp, url_prefix="/hospital")
    app.register_blueprint(admin_bp, url_prefix="/admin")

    @app.before_request
    def csrf_protect():
        if app.config.get("WTF_CSRF_ENABLED") and request.method == "POST":
            token = request.form.get("csrf_token")
            if not token or not secrets.compare_digest(token, session.get("_csrf", "")):
                abort(400, description="Invalid or missing form token. Please reload the page and try again.")

    @app.context_processor
    def inject_globals():
        from flask_login import current_user

        from .models import Notification

        unread, recent = 0, []
        if current_user.is_authenticated:
            unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
            recent = (
                Notification.query.filter_by(user_id=current_user.id)
                .order_by(Notification.created_at.desc(), Notification.id.desc())
                .limit(6)
                .all()
            )
        from .models import COMPONENT_NAMES

        return {
            "COMPONENTS": COMPONENT_NAMES,
            "csrf_token": _csrf_token,
            "BLOOD_GROUPS": BLOOD_GROUPS,
            "today": date.today(),
            "now_year": date.today().year,
            "unread_count": unread,
            "recent_notifications": recent,
        }

    @app.template_filter("ago")
    def time_ago(value):
        if not value:
            return ""
        secs = int((utcnow() - value).total_seconds())
        for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
            if secs >= size:
                n = secs // size
                return f"{n} {unit}{'s' if n != 1 else ''} ago"
        return "just now"

    @app.template_filter("dt")
    def fmt_dt(value, fmt="%d %b %Y"):
        if not value:
            return "—"
        return value.strftime(fmt if isinstance(value, (date, datetime)) else fmt)

    @app.after_request
    def send_queued_emails(response):
        from .mailer import flush_pending

        try:
            flush_pending(app)
        except Exception:  # never let email problems break a page
            app.logger.exception("Email flush failed")
        return response

    with app.app_context():
        db.create_all()
        _auto_migrate()
        _ensure_defaults()

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.password_option()
    def create_admin(email, password):
        """Create a blood bank administrator account."""
        if User.query.filter_by(email=email.lower()).first():
            click.echo("A user with that email already exists.")
            return
        u = User(email=email.lower(), role=ROLE_ADMIN)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f"Administrator {email} created.")

    @app.cli.command("seed")
    def seed_cmd():
        """Load sample donors, hospitals, inventory and requests."""
        from .seed import seed

        seed()
        click.echo("Sample data loaded. See README for demo logins.")

    return app
