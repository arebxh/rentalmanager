import csv
import hmac
import io
import os
import smtplib
import sqlite3
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from json import dumps
from pathlib import Path
from uuid import uuid4

import certifi
from flask import (
    Flask,
    Response,
    g,
    jsonify,
    redirect,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
UPLOAD_DIR = BASE_DIR / "uploads"
DB_PATH = INSTANCE_DIR / "rental_manager.sqlite3"

ALLOWED_LEASE_EXTENSIONS = {"pdf", "doc", "docx", "png", "jpg", "jpeg"}


def load_env_file():
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_env_file()


def create_app():
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-me-in-production")
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
    app.config["UPLOAD_FOLDER"] = UPLOAD_DIR
    INSTANCE_DIR.mkdir(exist_ok=True)
    UPLOAD_DIR.mkdir(exist_ok=True)

    @app.before_request
    def before_request():
        g.db = connect_db()

    @app.after_request
    def after_request(response):
        add_cors_headers(response)
        db = getattr(g, "db", None)
        if db is not None:
            db.close()
        return response

    @app.route("/")
    def index():
        return app.send_static_file("index.html")

    @app.route("/api/health")
    def health():
        return jsonify({"ok": True, "app": "Rental Manager"})

    @app.route("/api/demo/reset", methods=["POST"])
    @login_required
    def reset_demo():
        reset_demo_data(g.db)
        return jsonify({"message": "Demo data reset", "counts": table_counts(g.db)})

    @app.route("/api/auth/login", methods=["POST"])
    def login():
        body = request.get_json(force=True)
        email = body.get("email", "").strip().lower()
        password = body.get("password", "")
        admin = query_one("SELECT * FROM admins WHERE email = ?", (email,))
        if not admin or not check_password_hash(admin["password_hash"], password):
            return error("Invalid email or password", 401)
        session["admin_id"] = admin["id"]
        return jsonify({"message": "Logged in", "admin": public_admin(admin)})

    @app.route("/api/auth/logout", methods=["POST"])
    def logout():
        session.clear()
        return jsonify({"message": "Logged out"})

    @app.route("/api/auth/me")
    def me():
        admin = current_admin()
        return jsonify({"admin": public_admin(admin) if admin else None})

    @app.route("/api/dashboard")
    @login_required
    def dashboard():
        today = date.today()
        month = request.args.get("month") or today.strftime("%Y-%m")
        payments = query_all(
            """
            SELECT rp.*, t.name AS tenant_name, t.rent_amount, t.status AS tenant_status
            FROM rent_payments rp
            JOIN tenants t ON t.id = rp.tenant_id
            WHERE rp.rent_month = ?
            ORDER BY rp.due_date ASC
            """,
            (month,),
        )
        total_expected = sum(float(row["rent_amount"] or 0) for row in payments)
        total_collected = sum(float(row["amount_paid"] or 0) for row in payments)
        unpaid_or_late = [
            dict(row)
            for row in payments
            if row["status"] in ("unpaid", "late", "partially_paid")
        ]
        lease_expiring = query_all(
            """
            SELECT id, name, unit_number, lease_end_date, email
            FROM tenants
            WHERE status = 'active'
              AND lease_end_date IS NOT NULL
              AND lease_end_date BETWEEN ? AND ?
            ORDER BY lease_end_date ASC
            """,
            (today.isoformat(), (today + timedelta(days=60)).isoformat()),
        )
        deposits_pending = query_all(
            """
            SELECT d.*, t.name AS tenant_name, t.unit_number
            FROM deposits d
            JOIN tenants t ON t.id = d.tenant_id
            WHERE d.status = 'pending'
            ORDER BY t.name
            """
        )
        occupied = query_one(
            "SELECT COUNT(*) AS count FROM properties WHERE status = 'occupied'"
        )["count"]
        vacant = query_one(
            "SELECT COUNT(*) AS count FROM properties WHERE status = 'vacant'"
        )["count"]
        return jsonify(
            {
                "month": month,
                "total_rent_expected": total_expected,
                "rent_collected": total_collected,
                "rent_outstanding": max(total_expected - total_collected, 0),
                "unpaid_or_late_count": len(unpaid_or_late),
                "unpaid_or_late": unpaid_or_late,
                "lease_expiring_soon": [dict(row) for row in lease_expiring],
                "deposits_pending": [dict(row) for row in deposits_pending],
                "properties": {"occupied": occupied, "vacant": vacant},
            }
        )

    @app.route("/api/tenants", methods=["GET", "POST"])
    @login_required
    def tenants():
        if request.method == "GET":
            rows = query_all(
                """
                SELECT t.*, p.address AS property_address
                FROM tenants t
                LEFT JOIN properties p ON p.id = t.property_id
                ORDER BY t.name
                """
            )
            return jsonify([dict(row) for row in rows])

        body = request.get_json(force=True)
        tenant_id = execute_insert(
            """
            INSERT INTO tenants (
                name, phone, email, property_id, unit_number, rent_amount,
                lease_start_date, lease_end_date, deposit_amount, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tenant_payload(body),
        )
        sync_property_assignment(body.get("property_id"), tenant_id)
        create_current_month_payment_for_tenant(tenant_id)
        create_or_update_deposit(tenant_id, body)
        return jsonify(get_tenant(tenant_id)), 201

    @app.route("/api/tenants/<int:tenant_id>", methods=["GET", "PUT", "DELETE"])
    @login_required
    def tenant_detail(tenant_id):
        tenant = get_tenant(tenant_id)
        if not tenant:
            return error("Tenant not found", 404)
        if request.method == "GET":
            return jsonify(tenant)
        if request.method == "DELETE":
            execute("UPDATE properties SET tenant_id = NULL, status = 'vacant' WHERE tenant_id = ?", (tenant_id,))
            execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
            return jsonify({"message": "Tenant deleted"})

        body = request.get_json(force=True)
        old_property_id = tenant.get("property_id")
        execute(
            """
            UPDATE tenants
               SET name = ?, phone = ?, email = ?, property_id = ?, unit_number = ?,
                   rent_amount = ?, lease_start_date = ?, lease_end_date = ?,
                   deposit_amount = ?, status = ?, updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            tenant_payload(body) + (tenant_id,),
        )
        if old_property_id and old_property_id != body.get("property_id"):
            sync_property_assignment(old_property_id, None)
        sync_property_assignment(body.get("property_id"), tenant_id)
        create_or_update_deposit(tenant_id, body)
        return jsonify(get_tenant(tenant_id))

    @app.route("/api/properties", methods=["GET", "POST"])
    @login_required
    def properties():
        if request.method == "GET":
            rows = query_all(
                """
                SELECT p.*, t.name AS tenant_name
                FROM properties p
                LEFT JOIN tenants t ON t.id = p.tenant_id
                ORDER BY p.address, p.unit_number
                """
            )
            return jsonify([dict(row) for row in rows])
        body = request.get_json(force=True)
        property_id = execute_insert(
            """
            INSERT INTO properties (address, unit_number, monthly_rent, deposit_required, tenant_id, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            property_payload(body),
        )
        return jsonify(get_property(property_id)), 201

    @app.route("/api/properties/<int:property_id>", methods=["GET", "PUT", "DELETE"])
    @login_required
    def property_detail(property_id):
        prop = get_property(property_id)
        if not prop:
            return error("Property not found", 404)
        if request.method == "GET":
            return jsonify(prop)
        if request.method == "DELETE":
            execute("UPDATE tenants SET property_id = NULL WHERE property_id = ?", (property_id,))
            execute("DELETE FROM properties WHERE id = ?", (property_id,))
            return jsonify({"message": "Property deleted"})
        body = request.get_json(force=True)
        execute(
            """
            UPDATE properties
               SET address = ?, unit_number = ?, monthly_rent = ?, deposit_required = ?,
                   tenant_id = ?, status = ?, updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            property_payload(body) + (property_id,),
        )
        return jsonify(get_property(property_id))

    @app.route("/api/rent-payments", methods=["GET", "POST"])
    @login_required
    def rent_payments():
        if request.method == "GET":
            tenant_id = request.args.get("tenant_id")
            month = request.args.get("month")
            sql = """
                SELECT rp.*, t.name AS tenant_name, t.email AS tenant_email, t.unit_number
                FROM rent_payments rp
                JOIN tenants t ON t.id = rp.tenant_id
                WHERE 1 = 1
            """
            params = []
            if tenant_id:
                sql += " AND rp.tenant_id = ?"
                params.append(tenant_id)
            if month:
                sql += " AND rp.rent_month = ?"
                params.append(month)
            sql += " ORDER BY rp.due_date DESC, t.name"
            return jsonify([dict(row) for row in query_all(sql, params)])

        body = request.get_json(force=True)
        payment_id = execute_insert(
            """
            INSERT INTO rent_payments (
                tenant_id, rent_month, due_date, status, payment_date,
                amount_due, amount_paid, payment_method, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rent_payment_payload(body),
        )
        return jsonify(get_rent_payment(payment_id)), 201

    @app.route("/api/rent-payments/<int:payment_id>", methods=["GET", "PUT", "DELETE"])
    @login_required
    def rent_payment_detail(payment_id):
        payment = get_rent_payment(payment_id)
        if not payment:
            return error("Rent payment not found", 404)
        if request.method == "GET":
            return jsonify(payment)
        if request.method == "DELETE":
            execute("DELETE FROM rent_payments WHERE id = ?", (payment_id,))
            return jsonify({"message": "Rent payment deleted"})
        body = request.get_json(force=True)
        execute(
            """
            UPDATE rent_payments
               SET tenant_id = ?, rent_month = ?, due_date = ?, status = ?, payment_date = ?,
                   amount_due = ?, amount_paid = ?, payment_method = ?, notes = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            rent_payment_payload(body) + (payment_id,),
        )
        updated = get_rent_payment(payment_id)
        if updated["status"] == "paid" and body.get("send_acknowledgment", True):
            send_payment_acknowledgment(updated)
        return jsonify(updated)

    @app.route("/api/deposits", methods=["GET"])
    @login_required
    def deposits():
        rows = query_all(
            """
            SELECT d.*, t.name AS tenant_name, t.unit_number
            FROM deposits d
            JOIN tenants t ON t.id = d.tenant_id
            ORDER BY t.name
            """
        )
        return jsonify([dict(row) for row in rows])

    @app.route("/api/deposits/<int:deposit_id>", methods=["PUT"])
    @login_required
    def deposit_detail(deposit_id):
        body = request.get_json(force=True)
        execute(
            """
            UPDATE deposits
               SET amount = ?, status = ?, payment_date = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                money(body.get("amount")),
                choice(body.get("status"), ("paid", "pending", "refunded", "deducted"), "pending"),
                nullable(body.get("payment_date")),
                nullable(body.get("notes")),
                deposit_id,
            ),
        )
        row = query_one("SELECT * FROM deposits WHERE id = ?", (deposit_id,))
        if not row:
            return error("Deposit not found", 404)
        return jsonify(dict(row))

    @app.route("/api/leases", methods=["GET", "POST"])
    @login_required
    def leases():
        if request.method == "GET":
            tenant_id = request.args.get("tenant_id")
            if tenant_id:
                rows = query_all(
                    """
                    SELECT l.*, t.name AS tenant_name
                    FROM leases l
                    JOIN tenants t ON t.id = l.tenant_id
                    WHERE l.tenant_id = ?
                    ORDER BY l.uploaded_at DESC
                    """,
                    (tenant_id,),
                )
            else:
                rows = query_all(
                    """
                    SELECT l.*, t.name AS tenant_name
                    FROM leases l
                    JOIN tenants t ON t.id = l.tenant_id
                    ORDER BY l.uploaded_at DESC
                    """
                )
            return jsonify([dict(row) for row in rows])

        tenant_id = request.form.get("tenant_id")
        if not tenant_id or not get_tenant(int(tenant_id)):
            return error("Valid tenant_id is required", 400)
        uploaded = request.files.get("lease_file")
        if not uploaded or uploaded.filename == "":
            return error("lease_file is required", 400)
        if not allowed_file(uploaded.filename):
            return error("Lease file type is not allowed", 400)
        original_name = secure_filename(uploaded.filename)
        stored_name = f"{uuid4().hex}_{original_name}"
        uploaded.save(UPLOAD_DIR / stored_name)
        lease_id = execute_insert(
            """
            INSERT INTO leases (tenant_id, original_filename, stored_filename, content_type, file_size)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                tenant_id,
                original_name,
                stored_name,
                uploaded.content_type,
                (UPLOAD_DIR / stored_name).stat().st_size,
            ),
        )
        return jsonify(get_lease(lease_id)), 201

    @app.route("/api/leases/<int:lease_id>/download")
    @login_required
    def download_lease(lease_id):
        lease = get_lease(lease_id)
        if not lease:
            return error("Lease not found", 404)
        return send_from_directory(
            UPLOAD_DIR,
            lease["stored_filename"],
            as_attachment=True,
            download_name=lease["original_filename"],
        )

    @app.route("/api/reminders/generate", methods=["POST"])
    @login_required
    def generate_reminders():
        body = request.get_json(silent=True) or {}
        return jsonify(run_rent_reminders(body))

    @app.route("/api/reminders/cron", methods=["POST"])
    def cron_reminders():
        if not valid_cron_secret(request):
            return error("Invalid or missing cron secret", 401)
        body = request.get_json(silent=True) or {}
        return jsonify(run_rent_reminders(body))

    @app.route("/api/reminders/test", methods=["POST"])
    @login_required
    def test_reminder():
        body = request.get_json(silent=True) or {}
        recipient = nullable(body.get("recipient"))
        if not recipient:
            admin = current_admin()
            recipient = admin["email"] if admin else None
        if not recipient:
            return error("A recipient email is required", 400)

        payment_id = body.get("rent_payment_id")
        if payment_id:
            payment = get_rent_payment(int(payment_id))
        else:
            payment = query_one(
                """
                SELECT rp.*, t.name AS tenant_name, t.email AS tenant_email, t.unit_number
                FROM rent_payments rp
                JOIN tenants t ON t.id = rp.tenant_id
                WHERE rp.status IN ('unpaid', 'late', 'partially_paid')
                ORDER BY rp.due_date ASC
                LIMIT 1
                """
            )
            payment = dict(payment) if payment else None
        if not payment:
            return error("No unpaid, late, or partially paid rent payment was found for a test reminder", 404)

        message = render_rent_reminder(payment)
        subject = f"Test rent reminder for {payment['tenant_name']}"
        log_id = log_message(
            tenant_id=payment["tenant_id"],
            rent_payment_id=payment["id"],
            message_type="rent_reminder",
            subject=subject,
            body=message,
            recipient=recipient,
        )
        maybe_send_email(recipient, subject, message, log_id)
        return jsonify(dict(query_one("SELECT * FROM message_logs WHERE id = ?", (log_id,))))

    @app.route("/api/messages")
    @login_required
    def messages():
        rows = query_all(
            """
            SELECT ml.*, t.name AS tenant_name
            FROM message_logs ml
            LEFT JOIN tenants t ON t.id = ml.tenant_id
            ORDER BY ml.created_at DESC
            LIMIT 100
            """
        )
        return jsonify([dict(row) for row in rows])

    @app.route("/api/reports/monthly-income.csv")
    @login_required
    def monthly_income_csv():
        month = request.args.get("month") or date.today().strftime("%Y-%m")
        rows = query_all(
            """
            SELECT t.name, t.unit_number, rp.rent_month, rp.amount_due, rp.amount_paid,
                   rp.status, rp.payment_date, rp.payment_method
            FROM rent_payments rp
            JOIN tenants t ON t.id = rp.tenant_id
            WHERE rp.rent_month = ?
            ORDER BY t.name
            """,
            (month,),
        )
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Tenant", "Unit", "Month", "Amount Due", "Amount Paid", "Status", "Payment Date", "Method"])
        for row in rows:
            writer.writerow([row[key] for key in row.keys()])
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename=monthly-income-{month}.csv"},
        )

    return app


def connect_db():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def add_cors_headers(response):
    allowed_origins = {
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        os.environ.get("FRONTEND_ORIGIN", ""),
    }
    origin = request.headers.get("Origin")
    if origin in allowed_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Vary"] = "Origin"
    return response


def init_db():
    INSTANCE_DIR.mkdir(exist_ok=True)
    UPLOAD_DIR.mkdir(exist_ok=True)
    db = connect_db()
    schema_path = BASE_DIR / "schema.sql"
    db.executescript(schema_path.read_text())
    admin_exists = db.execute("SELECT 1 FROM admins LIMIT 1").fetchone()
    if not admin_exists:
        db.execute(
            "INSERT INTO admins (email, password_hash) VALUES (?, ?)",
            ("admin@example.com", generate_password_hash("admin123")),
        )
        seed_data(db)
    db.commit()
    db.close()


def seed_data(db):
    properties = [
        ("100 Main Street", "Apt 1", 1200, 1200, "occupied"),
        ("100 Main Street", "Apt 2", 1350, 1350, "occupied"),
        ("200 Park Avenue", "Unit 3", 1500, 1500, "occupied"),
    ]
    property_ids = []
    for prop in properties:
        cursor = db.execute(
            "INSERT INTO properties (address, unit_number, monthly_rent, deposit_required, status) VALUES (?, ?, ?, ?, ?)",
            prop,
        )
        property_ids.append(cursor.lastrowid)

    today = date.today()
    tenants = [
        ("Amira Khan", "555-0101", "amira@example.com", property_ids[0], "Apt 1", 1200, "2026-01-01", "2026-12-31", 1200, "active"),
        ("Jordan Lee", "555-0102", "jordan@example.com", property_ids[1], "Apt 2", 1350, "2026-02-01", "2027-01-31", 1350, "active"),
        ("Sofia Garcia", "555-0103", "sofia@example.com", property_ids[2], "Unit 3", 1500, "2026-03-01", "2027-02-28", 1500, "active"),
    ]
    tenant_ids = []
    for tenant in tenants:
        cursor = db.execute(
            """
            INSERT INTO tenants (
                name, phone, email, property_id, unit_number, rent_amount,
                lease_start_date, lease_end_date, deposit_amount, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tenant,
        )
        tenant_id = cursor.lastrowid
        tenant_ids.append(tenant_id)
        db.execute("UPDATE properties SET tenant_id = ? WHERE id = ?", (tenant_id, tenant[3]))
        db.execute(
            "INSERT INTO deposits (tenant_id, amount, status, payment_date, notes) VALUES (?, ?, ?, ?, ?)",
            (tenant_id, tenant[8], "paid", tenant[6], "Opening balance"),
        )

    month = today.strftime("%Y-%m")
    due_date = today.replace(day=1).isoformat()
    statuses = ["paid", "unpaid", "partially_paid"]
    paid_amounts = [1200, 0, 800]
    methods = ["Bank transfer", None, "Cash"]
    payment_dates = [today.isoformat(), None, today.isoformat()]
    for tenant_id, tenant, status, amount_paid, method, paid_on in zip(tenant_ids, tenants, statuses, paid_amounts, methods, payment_dates):
        db.execute(
            """
            INSERT INTO rent_payments (
                tenant_id, rent_month, due_date, status, payment_date,
                amount_due, amount_paid, payment_method, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tenant_id, month, due_date, status, paid_on, tenant[5], amount_paid, method, "Seed payment"),
        )


def reset_demo_data(db):
    for upload in UPLOAD_DIR.iterdir():
        if upload.is_file() and upload.name != ".gitkeep":
            upload.unlink()

    for table in ("message_logs", "leases", "rent_payments", "deposits", "tenants", "properties"):
        db.execute(f"DELETE FROM {table}")
    db.execute(
        "DELETE FROM sqlite_sequence WHERE name IN (?, ?, ?, ?, ?, ?)",
        ("message_logs", "leases", "rent_payments", "deposits", "tenants", "properties"),
    )
    seed_data(db)
    db.commit()


def table_counts(db):
    return {
        table: db.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()["count"]
        for table in ("tenants", "properties", "leases", "deposits", "rent_payments", "message_logs")
    }


def query_all(sql, params=()):
    return g.db.execute(sql, params).fetchall()


def query_one(sql, params=()):
    return g.db.execute(sql, params).fetchone()


def execute(sql, params=()):
    g.db.execute(sql, params)
    g.db.commit()


def execute_insert(sql, params=()):
    cursor = g.db.execute(sql, params)
    g.db.commit()
    return cursor.lastrowid


def current_admin():
    admin_id = session.get("admin_id")
    if not admin_id:
        return None
    return query_one("SELECT * FROM admins WHERE id = ?", (admin_id,))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_admin():
            return error("Authentication required", 401)
        return view(*args, **kwargs)

    return wrapped


def public_admin(admin):
    return {"id": admin["id"], "email": admin["email"]}


def error(message, status):
    return jsonify({"error": message}), status


def nullable(value):
    if value in ("", None):
        return None
    return value


def money(value):
    if value in ("", None):
        return 0
    return round(float(value), 2)


def choice(value, allowed, default):
    return value if value in allowed else default


def valid_cron_secret(req):
    expected = os.environ.get("CRON_SECRET")
    if not expected:
        return False
    authorization = req.headers.get("Authorization", "")
    token = ""
    if authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
    token = token or req.headers.get("X-Cron-Secret", "").strip()
    return hmac.compare_digest(token, expected)


def run_rent_reminders(body):
    today = parse_date(body.get("today")) or date.today()
    days = body.get("days_before", [5, 1, 0])
    include_overdue = bool(body.get("include_overdue", False))
    created = []
    skipped = 0
    duplicates = 0
    for payment in query_all(
        """
        SELECT rp.*, t.name AS tenant_name, t.email AS tenant_email, t.unit_number, t.rent_amount
        FROM rent_payments rp
        JOIN tenants t ON t.id = rp.tenant_id
        WHERE rp.status IN ('unpaid', 'late', 'partially_paid')
        """
    ):
        due = parse_date(payment["due_date"])
        if due is None:
            skipped += 1
            continue
        days_until_due = (due - today).days
        should_send = days_until_due in days or (include_overdue and days_until_due <= 0)
        if not should_send:
            skipped += 1
            continue

        existing = query_one(
            """
            SELECT id
            FROM message_logs
            WHERE rent_payment_id = ?
              AND message_type = 'rent_reminder'
              AND date(created_at) = ?
            LIMIT 1
            """,
            (payment["id"], today.isoformat()),
        )
        if existing:
            duplicates += 1
            continue

        subject = f"Rent reminder for {payment['rent_month']}"
        message = render_rent_reminder(payment)
        log_id = log_message(
            tenant_id=payment["tenant_id"],
            rent_payment_id=payment["id"],
            message_type="rent_reminder",
            subject=subject,
            body=message,
            recipient=payment["tenant_email"],
        )
        maybe_send_email(payment["tenant_email"], subject, message, log_id)
        created.append(dict(query_one("SELECT * FROM message_logs WHERE id = ?", (log_id,))))
    return {
        "created": created,
        "skipped": skipped,
        "duplicates": duplicates,
        "today": today.isoformat(),
        "days_before": days,
        "include_overdue": include_overdue,
    }


def tenant_payload(body):
    return (
        body.get("name", "").strip(),
        nullable(body.get("phone")),
        nullable(body.get("email")),
        body.get("property_id") or None,
        nullable(body.get("unit_number")),
        money(body.get("rent_amount")),
        nullable(body.get("lease_start_date")),
        nullable(body.get("lease_end_date")),
        money(body.get("deposit_amount")),
        choice(body.get("status"), ("active", "moved_out", "pending"), "active"),
    )


def property_payload(body):
    tenant_id = body.get("tenant_id") or None
    return (
        body.get("address", "").strip(),
        body.get("unit_number", "").strip(),
        money(body.get("monthly_rent")),
        money(body.get("deposit_required")),
        tenant_id,
        choice(body.get("status"), ("occupied", "vacant"), "occupied" if tenant_id else "vacant"),
    )


def rent_payment_payload(body):
    return (
        body.get("tenant_id"),
        body.get("rent_month"),
        body.get("due_date"),
        choice(body.get("status"), ("paid", "unpaid", "late", "partially_paid"), "unpaid"),
        nullable(body.get("payment_date")),
        money(body.get("amount_due")),
        money(body.get("amount_paid")),
        nullable(body.get("payment_method")),
        nullable(body.get("notes")),
    )


def get_tenant(tenant_id):
    row = query_one(
        """
        SELECT t.*, p.address AS property_address
        FROM tenants t
        LEFT JOIN properties p ON p.id = t.property_id
        WHERE t.id = ?
        """,
        (tenant_id,),
    )
    return dict(row) if row else None


def get_property(property_id):
    row = query_one(
        """
        SELECT p.*, t.name AS tenant_name
        FROM properties p
        LEFT JOIN tenants t ON t.id = p.tenant_id
        WHERE p.id = ?
        """,
        (property_id,),
    )
    return dict(row) if row else None


def get_rent_payment(payment_id):
    row = query_one(
        """
        SELECT rp.*, t.name AS tenant_name, t.email AS tenant_email, t.unit_number
        FROM rent_payments rp
        JOIN tenants t ON t.id = rp.tenant_id
        WHERE rp.id = ?
        """,
        (payment_id,),
    )
    return dict(row) if row else None


def get_lease(lease_id):
    row = query_one(
        """
        SELECT l.*, t.name AS tenant_name
        FROM leases l
        JOIN tenants t ON t.id = l.tenant_id
        WHERE l.id = ?
        """,
        (lease_id,),
    )
    return dict(row) if row else None


def sync_property_assignment(property_id, tenant_id):
    if not property_id:
        return
    execute(
        "UPDATE properties SET tenant_id = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (tenant_id, "occupied" if tenant_id else "vacant", property_id),
    )


def create_or_update_deposit(tenant_id, body):
    existing = query_one("SELECT id FROM deposits WHERE tenant_id = ?", (tenant_id,))
    payload = (
        money(body.get("deposit_amount")),
        choice(body.get("deposit_status"), ("paid", "pending", "refunded", "deducted"), "pending"),
        nullable(body.get("deposit_payment_date")),
        nullable(body.get("deposit_notes")),
    )
    if existing:
        execute(
            """
            UPDATE deposits SET amount = ?, status = ?, payment_date = ?, notes = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE tenant_id = ?
            """,
            payload + (tenant_id,),
        )
    else:
        execute(
            "INSERT INTO deposits (tenant_id, amount, status, payment_date, notes) VALUES (?, ?, ?, ?, ?)",
            (tenant_id,) + payload,
        )


def create_current_month_payment_for_tenant(tenant_id):
    tenant = get_tenant(tenant_id)
    if not tenant or tenant["status"] != "active":
        return
    month = date.today().strftime("%Y-%m")
    existing = query_one(
        "SELECT id FROM rent_payments WHERE tenant_id = ? AND rent_month = ?",
        (tenant_id, month),
    )
    if existing:
        return
    due_date = date.today().replace(day=1).isoformat()
    execute(
        """
        INSERT INTO rent_payments (tenant_id, rent_month, due_date, status, amount_due, amount_paid)
        VALUES (?, ?, ?, 'unpaid', ?, 0)
        """,
        (tenant_id, month, due_date, tenant["rent_amount"]),
    )


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_LEASE_EXTENSIONS


def parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def render_rent_reminder(payment):
    unit = payment["unit_number"] or "your unit"
    instructions = os.environ.get(
        "PAYMENT_INSTRUCTIONS",
        "Please pay using the landlord's preferred payment method. Contact your property manager if you need the payment link or account details.",
    )
    return (
        f"Hello {payment['tenant_name']},\n\n"
        f"This is a friendly reminder that rent for {unit} is due.\n\n"
        f"Tenant: {payment['tenant_name']}\n"
        f"Unit/Apartment: {unit}\n"
        f"Rent month: {payment['rent_month']}\n"
        f"Rent amount due: ${float(payment['amount_due']):,.2f}\n"
        f"Amount already paid: ${float(payment['amount_paid'] or 0):,.2f}\n"
        f"Due date: {payment['due_date']}\n\n"
        f"Payment instructions: {instructions}\n\n"
        "Thank you."
    )


def send_payment_acknowledgment(payment):
    unit = payment["unit_number"] or "your unit"
    body = (
        f"Hello {payment['tenant_name']},\n\n"
        "Thank you. This message confirms your rent payment has been recorded.\n\n"
        f"Tenant: {payment['tenant_name']}\n"
        f"Unit/Apartment: {unit}\n"
        f"Rent month: {payment['rent_month']}\n"
        f"Amount received: ${float(payment['amount_paid']):,.2f}\n"
        f"Payment date: {payment['payment_date'] or date.today().isoformat()}\n"
        f"Payment method: {payment['payment_method'] or 'Not specified'}\n\n"
        "Please keep this acknowledgment for your records."
    )
    subject = f"Rent payment received for {payment['rent_month']}"
    log_id = log_message(
        tenant_id=payment["tenant_id"],
        rent_payment_id=payment["id"],
        message_type="payment_acknowledgment",
        subject=subject,
        body=body,
        recipient=payment["tenant_email"],
    )
    maybe_send_email(payment["tenant_email"], subject, body, log_id)


def log_message(tenant_id, rent_payment_id, message_type, subject, body, recipient):
    return execute_insert(
        """
        INSERT INTO message_logs (
            tenant_id, rent_payment_id, message_type, subject, body, recipient, status
        ) VALUES (?, ?, ?, ?, ?, ?, 'queued')
        """,
        (tenant_id, rent_payment_id, message_type, subject, body, recipient),
    )


def maybe_send_email(recipient, subject, body, log_id):
    if not recipient:
        execute("UPDATE message_logs SET status = 'queued', error = ? WHERE id = ?", ("Missing recipient email", log_id))
        return
    provider = os.environ.get("EMAIL_PROVIDER", "smtp").strip().lower()
    if provider == "sendgrid":
        configured = bool(os.environ.get("SENDGRID_API_KEY") and (os.environ.get("EMAIL_FROM") or os.environ.get("SENDGRID_FROM")))
        missing_message = "SendGrid email settings are not configured"
    else:
        configured = bool(
            os.environ.get("SMTP_HOST")
            and (os.environ.get("EMAIL_FROM") or os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER"))
            and os.environ.get("SMTP_USER")
            and os.environ.get("SMTP_PASSWORD")
        )
        missing_message = "SMTP email settings are not configured"
    if not configured:
        execute("UPDATE message_logs SET status = 'queued', error = ? WHERE id = ?", (missing_message, log_id))
        return
    try:
        if provider == "sendgrid":
            send_sendgrid_email(recipient, subject, body)
        else:
            send_smtp_email(recipient, subject, body)
        execute(
            "UPDATE message_logs SET status = 'sent', sent_at = CURRENT_TIMESTAMP, error = NULL WHERE id = ?",
            (log_id,),
        )
    except Exception as exc:
        execute(
            "UPDATE message_logs SET status = 'failed', error = ? WHERE id = ?",
            (str(exc), log_id),
        )


def send_smtp_email(recipient, subject, body):
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    sender = os.environ.get("EMAIL_FROM") or os.environ.get("SMTP_FROM") or user
    port = int(os.environ.get("SMTP_PORT", "587"))
    use_ssl = os.environ.get("SMTP_USE_SSL", "0") == "1"
    use_tls = os.environ.get("SMTP_USE_TLS", "1") != "0"
    if not host:
        raise RuntimeError("SMTP_HOST is not configured")
    if not sender:
        raise RuntimeError("EMAIL_FROM or SMTP_FROM is not configured")
    if not user:
        raise RuntimeError("SMTP_USER is not configured")
    if not password:
        raise RuntimeError("SMTP_PASSWORD is not configured")

    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    context = verified_ssl_context()

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=int(os.environ.get("SMTP_TIMEOUT", "15"))) as smtp:
            smtp.login(user, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=int(os.environ.get("SMTP_TIMEOUT", "15"))) as smtp:
            if use_tls:
                smtp.starttls(context=context)
            smtp.login(user, password)
            smtp.send_message(message)


def verified_ssl_context():
    return ssl.create_default_context(cafile=certifi.where())


def send_sendgrid_email(recipient, subject, body):
    api_key = os.environ.get("SENDGRID_API_KEY")
    sender = os.environ.get("EMAIL_FROM") or os.environ.get("SENDGRID_FROM")
    if not api_key:
        raise RuntimeError("SENDGRID_API_KEY is not configured")
    if not sender:
        raise RuntimeError("EMAIL_FROM or SENDGRID_FROM is not configured")

    payload = {
        "personalizations": [{"to": [{"email": recipient}]}],
        "from": {"email": sender},
        "subject": subject,
        "content": [{"type": "text/plain", "value": body}],
    }
    request_data = dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "https://api.sendgrid.com/v3/mail/send",
        data=request_data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            if response.status >= 400:
                raise RuntimeError(f"SendGrid returned HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"SendGrid returned HTTP {exc.code}: {detail}") from exc


app = create_app()


if __name__ == "__main__":
    init_db()
    debug = os.environ.get("FLASK_DEBUG") == "1"
    app.run(debug=debug, use_reloader=False, host="127.0.0.1", port=5001)
