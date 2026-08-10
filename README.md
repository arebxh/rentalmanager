# Rental Manager

A full-stack rental property management app for small landlords. The app helps track tenants, apartments, rent payments, deposits, lease files, reminders, and payment acknowledgments from one admin dashboard.

## Features

- Admin login with session-based authentication
- Tenant CRUD: contact details, unit, rent amount, lease dates, deposit, and status
- Property CRUD: address, unit number, monthly rent, deposit requirement, and occupancy
- Rent tracking with paid, unpaid, late, and partially paid statuses
- Payment history by tenant and month
- Security deposit tracking with payment date, status, notes, deductions, and refunds
- Lease document upload and authenticated download
- Dashboard totals for expected rent, collected rent, outstanding rent, late/unpaid rent, expiring leases, and pending deposits
- Email-ready rent reminders and payment acknowledgments
- Gmail SMTP and SendGrid support
- Cron-friendly reminder endpoint with bearer-token protection
- Monthly income CSV export
- Demo data reset route for local testing
- BlueLease/Stitch-style frontend served directly by Flask

## Tech Stack

- Python
- Flask
- SQLite
- HTML, CSS, and vanilla JavaScript
- SMTP or SendGrid for email delivery
- Local file storage for lease uploads

## Project Structure

```text
rental-manager/
  app.py
  schema.sql
  requirements.txt
  .env.example
  static/
    index.html
    api.js
    styles.css
    app.js
  uploads/
    .gitkeep
  instance/
```

## Quick Start

```bash
python3 -m pip install -r requirements.txt
python3 app.py
```

Open:

```text
http://127.0.0.1:5001
```

Default demo login:

```text
admin@example.com
admin123
```

The app creates a local SQLite database in `instance/rental_manager.sqlite3` and seeds three sample apartments and tenants on first run.

## Environment Variables

Create a local `.env` file from the example:

```bash
cp .env.example .env
```

Never commit `.env`. It is ignored by `.gitignore`.

Recommended local values:

```env
SECRET_KEY=replace-with-a-long-random-secret
CRON_SECRET=replace-with-a-long-random-cron-secret
EMAIL_PROVIDER=smtp
PAYMENT_INSTRUCTIONS=Please pay rent by bank transfer, Zelle, or your usual payment link.
```

## Email Setup

Without email settings, reminders and acknowledgments are still recorded in `message_logs` with a queued or failed status. With email settings configured, the app sends real email.

### Gmail SMTP

Use a Gmail App Password, not your normal Gmail password.

```env
EMAIL_PROVIDER=smtp
EMAIL_FROM=your-email@gmail.com
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USE_TLS=1
SMTP_USE_SSL=0
SMTP_TIMEOUT=15
SMTP_USER=your-email@gmail.com
SMTP_PASSWORD=your-gmail-app-password
```

### SendGrid

Use a verified sender address in SendGrid.

```env
EMAIL_PROVIDER=sendgrid
EMAIL_FROM=verified-sender@example.com
SENDGRID_API_KEY=SG.your-sendgrid-api-key
```

## API Routes

```text
GET    /api/health
POST   /api/demo/reset
POST   /api/auth/login
POST   /api/auth/logout
GET    /api/auth/me
GET    /api/dashboard
GET    /api/tenants
POST   /api/tenants
GET    /api/tenants/<id>
PUT    /api/tenants/<id>
DELETE /api/tenants/<id>
GET    /api/properties
POST   /api/properties
GET    /api/properties/<id>
PUT    /api/properties/<id>
DELETE /api/properties/<id>
GET    /api/rent-payments
POST   /api/rent-payments
GET    /api/rent-payments/<id>
PUT    /api/rent-payments/<id>
DELETE /api/rent-payments/<id>
GET    /api/deposits
PUT    /api/deposits/<id>
GET    /api/leases
POST   /api/leases
GET    /api/leases/<id>/download
POST   /api/reminders/generate
POST   /api/reminders/cron
POST   /api/reminders/test
GET    /api/messages
GET    /api/reports/monthly-income.csv
```

## Reminder Scheduling

Use `POST /api/reminders/generate` from a logged-in browser session for manual reminders.

For unattended scheduling, use `POST /api/reminders/cron`. It requires:

```env
CRON_SECRET=replace-with-a-long-random-cron-secret
```

Example:

```bash
curl -fsS -X POST "https://YOUR-APP-URL/api/reminders/cron" \
  -H "Authorization: Bearer YOUR_CRON_SECRET" \
  -H "Content-Type: application/json" \
  -d '{}'
```

The cron route defaults to:

```json
{
  "days_before": [5, 1, 0],
  "include_overdue": false
}
```

Manual reminders can include overdue payments:

```json
{
  "include_overdue": true
}
```

## Frontend

The BlueLease frontend is merged into the Flask app and served from the same origin:

```text
http://127.0.0.1:5001
```

No separate frontend server is required for normal use.

If you later split the frontend out again, set a frontend origin:

```bash
export FRONTEND_ORIGIN="http://127.0.0.1:3000"
python3 app.py
```

## Local Testing

Run a quick backend smoke test:

```bash
python3 - <<'PY'
from app import app, init_db, DB_PATH
if DB_PATH.exists():
    DB_PATH.unlink()
init_db()
client = app.test_client()
assert client.get('/api/health').json['ok'] is True
assert client.post('/api/auth/login', json={'email': 'admin@example.com', 'password': 'admin123'}).status_code == 200
assert len(client.get('/api/tenants').json) == 3
assert len(client.get('/api/properties').json) == 3
assert client.get('/api/dashboard').status_code == 200
print('smoke ok')
PY
```

## Deployment Notes

For a simple deployment:

1. Deploy as a Flask web service.
2. Use `gunicorn app:app` as the production start command.
3. Add environment variables in the host dashboard.
4. Move from SQLite to Postgres before storing real tenant data in production.
5. Use persistent storage or cloud object storage for lease uploads.

Example production start command:

```bash
python -c "from app import init_db; init_db()" && gunicorn app:app
```

## Security Notes

- Do not commit `.env`, SQLite database files, uploaded leases, or real tenant data.
- Rotate credentials immediately if they are accidentally shared.
- Change the default admin email and password before any real deployment.
- This is a portfolio/demo project and should be hardened before production use.

## License

MIT
