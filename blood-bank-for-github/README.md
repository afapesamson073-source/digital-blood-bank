# Digital Blood Bank Management System

A web application that connects **blood donors**, **hospitals** and **blood bank administrators** through one central platform. It is built with Python Flask, Flask-SQLAlchemy, SQLite and Bootstrap, as set out in the project proposal.

## Quick start

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
flask --app run seed              # optional: load sample data
flask --app run run --debug       # open http://127.0.0.1:5000
```

On Windows, if `flask` is not found, use `python -m flask --app run run --port 5055` and open http://127.0.0.1:5055.

Create a real administrator account (instead of, or as well as, the demo one):

```bash
flask --app run create-admin
```

Run the tests (52 automated tests):

```bash
python -m pytest
```

To put the site online for free, see [DEPLOY.md](DEPLOY.md).

### Demo logins (after `seed`). Password for all: `password123`

| Role | Email | Notes |
|---|---|---|
| Administrator | `admin@bloodbank.local` | Full access |
| Hospital (verified) | `hospital1@bloodbank.local` to `hospital3@bloodbank.local` | Can search donors and request blood |
| Hospital (unverified) | `hospital4@bloodbank.local` | Shows the verification gate |
| Donor | `donor1@bloodbank.local` to `donor40@bloodbank.local` | `donor1` is O+ in Lagos |

All sample people and hospitals are fictional.

## Features by user type

**Donors** register an account with their blood group, location and contact details. They choose whether verified hospitals may see their phone number, can see their donation history and when they are next eligible to donate (56-day interval), and can switch their availability on or off at any time.

**Hospitals** register with a registration or licence number and must be **verified by the administrator** before they can see donor data. Once verified they can:
- search donors by blood group and city, optionally including compatible donor groups (for example, an A+ patient can receive from A+, A-, O+ and O-), sorted nearest first;
- see available blood units and run a compatibility check;
- submit blood requests for a component (whole blood, red cells, plasma or platelets) with urgency, a patient reference (not a name) and a required-by date;
- track each request's status, and cancel it while it is still pending.

**Administrators** have a dashboard with low-stock, expiry and verification alerts, and the pending requests sorted by urgency. They can:
- manage donor records and activate or deactivate any account;
- verify hospitals or revoke verification;
- manage inventory as batches, each with a component, branch, collection date and expiry date. Expired stock is excluded automatically and can be discarded in one step;
- approve or reject requests. Approving checks stock and deducts units from the batches that expire first; a request is later marked as dispatched (Fulfilled);
- record donations, which enforces the donation interval (with an override) and adds the unit to inventory;
- view reports with charts, a monthly report and CSV exports.

### Added in version 2

| Feature | Who | What it does |
|---|---|---|
| Notifications | Everyone | Bell icon with unread count. Admins hear about new requests, bookings, appeal replies, new hospitals and low stock; hospitals hear when requests are approved, rejected or dispatched; donors hear about appeals and get a thank-you after donating. |
| Donation appointments | Donors, admin | Donors book a date, time and site (3 donors per slot, closed Sundays, not before they are eligible). Admin marks each one *Donated* (records the donation and adds it to stock if screening passed) or *No-show*. |
| Emergency appeals | Admin, donors | When stock can't cover a request, **Appeal** alerts every available, eligible donor whose blood is compatible, optionally in one city. Donors answer "I can donate" and go straight to booking; the admin sees who replied, with phone numbers. |
| Audit log | Admin | Records logins, failed logins, every hospital donor search (with how many phone numbers were shown), CSV exports, approvals, stock changes and password resets. |
| Account security | All | Login locks for 15 minutes after 5 wrong passwords; the admin can reset a user's password to a one-time temporary password. |
| Donor motivation | Donors | Badges (1, 3, 5 and 10 donations) and a printable donation certificate for every donation. |
| Public info pages | Everyone | "Can I donate?" eligibility checker and a blood type compatibility chart. |
| Dark mode | Everyone | Follows the computer's setting and can be switched with the sun/moon icon; the choice is remembered. |

### Added in version 3

| Feature | Who | What it does |
|---|---|---|
| Email alerts | Everyone | Approvals, rejections, dispatches, appeals, bookings and emergency requests are also emailed (free Gmail SMTP). Donors can switch emails off in their profile. Every email is listed under **Records > Email outbox**, including ones not sent. |
| Donor map | Admin, hospitals | OpenStreetMap map showing how many available donors each city has, plus branches and hospitals. Individual donors are never shown. Donor search can sort nearest first with distance in km. |
| Blood components | All | Whole blood (42 days), red cells (42 days), plasma (1 year) and platelets (5 days), each with its own shelf life. Plasma and platelets use the reverse compatibility rule (AB plasma suits everyone). |
| Multiple branches | Admin | Several blood bank sites, stock per branch, and transfers between branches that keep the original expiry date and history. |
| QR labels and tracing | Admin | Every bag has a code (for example `DBB-000061`) and a printable QR label. **Trace** shows a bag's full journey: donor, transfers, and which hospital and patient reference received it. |
| Charts and monthly report | Admin | Charts of donations vs issues and donors by group (each with a table view), and a printable monthly report that saves as PDF. |
| Free hosting ready | - | `wsgi.py` entry point, `.env` settings file, and automatic database upgrades on start-up. See [DEPLOY.md](DEPLOY.md). |

## Turning on real email alerts (free)

Without this step the site still works: emails are recorded in the outbox as "Not sent: email not set up".

1. Use a Gmail account with 2-step verification turned on.
2. Go to https://myaccount.google.com/apppasswords and create an app password (16 letters).
3. In the project folder (next to `run.py`) create a file named `.env` containing:

   ```
   MAIL_USERNAME=yourname@gmail.com
   MAIL_PASSWORD=the16letterapppassword
   SITE_URL=http://127.0.0.1:5055
   ```

4. Restart the app. Demo accounts ending in `.local` are never emailed.

`.env` is listed in `.gitignore` so the password is not shared if the code is uploaded. Other settings you can put in `.env`: `SECRET_KEY`, `DATABASE_URL`, `MAIL_SERVER` (default `smtp.gmail.com`), `MAIL_PORT` (default 587), `MAIL_SENDER`.

## How objectives map to implementation

| Proposal objective | Where |
|---|---|
| 1. Centralised donor database | `Donor` model, `auth.register_donor`, `admin.donors` |
| 2. Search donors by group & location | `hospital.search_donors`, `main.donor_map` |
| 3. Hospitals submit blood requests | `hospital.new_request` |
| 4. Admin manages inventory | `admin.inventory`, `admin.transfers`, `BloodInventory` |
| 5. Track request status | `BloodRequest.status`: Pending -> Approved -> Fulfilled / Rejected / Cancelled |
| 6. Donation records & availability | `Donation` model, `admin.donations`, `donor.toggle_availability` |
| 7. Coordination between hospitals & blood bank | Verification, notifications, email alerts, shared stock view, dashboards |

## Database design

```
users (id, email, password_hash, role, is_active_account, created_at)
 +- donors    (id, user_id->users, full_name, blood_group, gender, date_of_birth, phone,
 |             city, state, is_available, consent_to_contact, email_alerts, created_at)
 |    +- donations (id, donor_id->donors, donation_date, units, location, notes, created_at)
 |    +- appointments, appeal_responses
 +- hospitals (id, user_id->users, name, registration_number, phone, address, city, state,
               is_verified, created_at)
      +- blood_requests (id, hospital_id->hospitals, blood_group, component, units, urgency,
                         patient_reference, reason, required_by, status, admin_note, ...)
blood_banks (id, name, city, is_main)
blood_inventory (id, blood_group, component, units, collection_date, expiry_date, source,
                 donation_id, bank_id->blood_banks, parent_id->blood_inventory, updated_at)
issues    (batch_id->blood_inventory, request_id->blood_requests, units)   -- traceability
transfers (from_bank, to_bank, blood_group, component, units, created_at)
notifications, appeals, audit_log, email_log
```

Each login is a `users` row with one role. Profile details live in `donors` or `hospitals`, linked one-to-one, so account and profile data are not duplicated. A donor's last donation date is derived from `donations` rather than stored twice.

## Data privacy and security

- Passwords are hashed with Werkzeug (PBKDF2/scrypt); plain-text passwords are never stored.
- Role-based access control: every view is guarded by `role_required(...)`, so other roles get HTTP 403.
- Only verified hospitals can search donors or request blood.
- Donor phone numbers are shown only when the donor has consented. Otherwise they are masked and the hospital goes through the blood bank. Donor emails are never shown to hospitals.
- The donor map shows counts per city only, never individual donors.
- Every form is CSRF-protected with a per-session token.
- Login rejects external `next=` redirects, locks after repeated failures, deactivated accounts cannot log in, and session cookies are HttpOnly and SameSite=Lax.
- Requests record a patient *reference* rather than patient names.
- The email password lives in `.env`, which is never committed.

## Project structure

```
run.py, wsgi.py, config.py, requirements.txt, DEPLOY.md
bloodbank/
  __init__.py       app factory, CSRF, auto database upgrade, CLI commands (seed, create-admin)
  models.py         tables, blood and component compatibility, stock logic, distance
  mailer.py         email alerts (SMTP) and the outbox
  auth.py           login / logout / registration / password change and reset
  main.py           home, map, eligibility and compatibility pages, notifications
  donor.py          donor dashboard, profile, history, appointments, certificates
  hospital.py       donor search, stock, requests
  admin.py          dashboard, records, inventory, branches, transfers, labels, tracing,
                    requests, donations, appeals, reports, monthly report, email outbox
  seed.py           sample data
  utils.py          access decorators, input parsing
  templates/        Jinja2 + Bootstrap 5 pages
  static/           CSS; Bootstrap, Bootstrap Icons, Leaflet and Chart.js bundled so it works offline
tests/              52 automated tests (test_app.py, test_new_features.py, test_v3_features.py)
```

## Possible future improvements

SMS alerts, integration with authorised national blood bank databases, and a mobile app for donors.
