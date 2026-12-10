import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _load_env_file():
    """Read simple KEY=value lines from a .env file next to this one (never committed)."""
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-change-me-in-production")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "instance", "bloodbank.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    # "None" (with SESSION_COOKIE_SECURE=1) lets login work when the site is shown inside
    # another page, as Hugging Face Spaces does. Keep "Lax" everywhere else.
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"  # set to 1 when served over HTTPS
    REMEMBER_COOKIE_SAMESITE = SESSION_COOKIE_SAMESITE
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_HTTPONLY = True
    # Shelf life of whole blood (days) and minimum interval between donations (days)
    BLOOD_SHELF_LIFE_DAYS = 42
    DONATION_INTERVAL_DAYS = 56
    WTF_CSRF_ENABLED = True

    # Email alerts (optional, free with a Gmail app password; see mailer.py)
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_SENDER = os.environ.get("MAIL_SENDER")
    SITE_URL = os.environ.get("SITE_URL")
    # Behind a hosting proxy (Render, Docker) trust its X-Forwarded-* headers so links use https
    BEHIND_PROXY = os.environ.get("BEHIND_PROXY", "0") == "1"

    # Hospital plans. Donors never pay; emergency requests are never blocked by a plan.
    PRO_MONTHLY_NGN = int(os.environ.get("PRO_MONTHLY_NGN", "25000"))
    PRO_YEARLY_NGN = int(os.environ.get("PRO_YEARLY_NGN", "250000"))
    FREE_REQUESTS_PER_MONTH = int(os.environ.get("FREE_REQUESTS_PER_MONTH", "3"))
    # Online payments (optional, free to set up at paystack.com). Without a key, hospitals pay by bank transfer
    # and the administrator switches their plan by hand.
    PAYSTACK_SECRET_KEY = os.environ.get("PAYSTACK_SECRET_KEY")
    BANK_TRANSFER_DETAILS = os.environ.get("BANK_TRANSFER_DETAILS")  # e.g. "GTBank 0123456789, Digital Blood Bank Ltd"


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
    MAIL_USERNAME = None
    MAIL_PASSWORD = None
    PAYSTACK_SECRET_KEY = None
    BANK_TRANSFER_DETAILS = None
