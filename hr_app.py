from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import sqlite3

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import secrets


STATUSES = ("Present", "Remote", "Sick", "Vacation")
LEAVE_STATUSES = ("Pending", "Approved", "Rejected")
PAYROLL_STATUSES = ("Draft", "Paid")


def create_app(database_path=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("HR_APP_SECRET") or secrets.token_hex(32),
        DATABASE=str(database_path or Path(__file__).with_name("hr_data.sqlite3")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    initialize_database(app.config["DATABASE"])

    @app.before_request
    def protect_post_requests():
        if request.method == "POST":
            token = session.get("csrf_token")
            if not token or not secrets.compare_digest(
                token, request.form.get("csrf_token", "")
            ):
                abort(400, description="Invalid form token. Reload the page and try again.")

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        return response

    @app.context_processor
    def inject_csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        today = date.today()
        return {
            "csrf_token": session["csrf_token"],
            "today_label": "{} {} {}".format(
                today.strftime("%A"), today.strftime("%B"), today.day
            ),
        }

    @app.teardown_appcontext
    def close_database(_error=None):
        database = g.pop("database", None)
        if database is not None:
            database.close()

    @app.get("/")
    def dashboard():
        database = get_database()
        stats = {
            "employees": database.execute(
                "SELECT COUNT(*) FROM employees WHERE active = 1"
            ).fetchone()[0],
            "departments": database.execute(
                "SELECT COUNT(*) FROM departments"
            ).fetchone()[0],
            "pending_leave": database.execute(
                "SELECT COUNT(*) FROM leave_requests WHERE status = 'Pending'"
            ).fetchone()[0],
            "today_attendance": database.execute(
                "SELECT COUNT(*) FROM attendance WHERE work_date = ?",
                (date.today().isoformat(),),
            ).fetchone()[0],
        }
        pending_requests = database.execute(
            """
            SELECT l.id, l.leave_type, l.start_date, l.end_date,
                   e.first_name, e.last_name
            FROM leave_requests l
            JOIN employees e ON e.id = l.employee_id
            WHERE l.status = 'Pending'
            ORDER BY l.start_date, l.id
            LIMIT 8
            """
        ).fetchall()
        return render_template(
            "dashboard.html", stats=stats, pending_requests=pending_requests
        )

    @app.route("/employees", methods=["GET", "POST"])
    def employees():
        database = get_database()
        if request.method == "POST":
            try:
                details = employee_form_data(request.form)
                with database:
                    database.execute(
                        """
                        INSERT INTO employees(
                            first_name, last_name, email, phone, job_title,
                            department_id, hire_date, salary_cents
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        details,
                    )
                flash("Employee added.", "success")
                return redirect(url_for("employees"))
            except (ValueError, sqlite3.IntegrityError) as error:
                flash(user_error(error), "error")

        return render_template(
            "employees.html",
            employees=database.execute(
                """
                SELECT e.*, d.name AS department_name
                FROM employees e
                JOIN departments d ON d.id = e.department_id
                WHERE e.active = 1
                ORDER BY e.last_name, e.first_name
                """
            ).fetchall(),
            departments=database.execute(
                "SELECT id, name FROM departments ORDER BY name"
            ).fetchall(),
        )

    @app.route("/employees/new", methods=["GET", "POST"])
    def new_employee():
        database = get_database()
        departments = database.execute(
            "SELECT id, name FROM departments ORDER BY name"
        ).fetchall()
        if request.method == "POST":
            try:
                details = employee_form_data(request.form)
                with database:
                    database.execute(
                        """
                        INSERT INTO employees(
                            first_name, last_name, email, phone, job_title,
                            department_id, hire_date, salary_cents
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        details,
                    )
                flash("Employee added.", "success")
                return redirect(url_for("employees"))
            except (ValueError, sqlite3.IntegrityError) as error:
                flash(user_error(error), "error")
        return render_template(
            "employee_form.html",
            employee=None,
            departments=departments,
            today=date.today().isoformat(),
        )

    @app.route("/employees/<int:employee_id>/edit", methods=["GET", "POST"])
    def edit_employee(employee_id):
        database = get_database()
        employee = database.execute(
            "SELECT * FROM employees WHERE id = ?", (employee_id,)
        ).fetchone()
        if employee is None:
            abort(404)
        departments = database.execute(
            "SELECT id, name FROM departments ORDER BY name"
        ).fetchall()
        if request.method == "POST":
            try:
                details = employee_form_data(request.form)
                with database:
                    database.execute(
                        """
                        UPDATE employees SET first_name = ?, last_name = ?,
                            email = ?, phone = ?, job_title = ?,
                            department_id = ?, hire_date = ?, salary_cents = ?
                        WHERE id = ?
                        """,
                        details + (employee_id,),
                    )
                flash("Employee details updated.", "success")
                return redirect(url_for("employees"))
            except (ValueError, sqlite3.IntegrityError) as error:
                flash(user_error(error), "error")
        return render_template(
            "employee_form.html",
            employee=employee,
            departments=departments,
            today=date.today().isoformat(),
        )

    @app.post("/employees/<int:employee_id>/deactivate")
    def deactivate_employee(employee_id):
        database = get_database()
        with database:
            cursor = database.execute(
                "UPDATE employees SET active = 0 WHERE id = ? AND active = 1",
                (employee_id,),
            )
        if cursor.rowcount:
            flash("Employee deactivated.", "success")
        else:
            flash("Employee was not found or is already inactive.", "error")
        return redirect(url_for("employees"))

    @app.route("/departments", methods=["GET", "POST"])
    def departments():
        database = get_database()
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            description = request.form.get("description", "").strip()
            if not name:
                flash("Department name is required.", "error")
            else:
                try:
                    with database:
                        database.execute(
                            "INSERT INTO departments(name, description) VALUES (?, ?)",
                            (name, description),
                        )
                    flash("Department added.", "success")
                    return redirect(url_for("departments"))
                except sqlite3.IntegrityError:
                    flash("A department with that name already exists.", "error")
        records = database.execute(
            """
            SELECT d.id, d.name, d.description, COUNT(e.id) AS employee_count
            FROM departments d
            LEFT JOIN employees e ON e.department_id = d.id AND e.active = 1
            GROUP BY d.id
            ORDER BY d.name
            """
        ).fetchall()
        return render_template("departments.html", departments=records)

    @app.route("/leave", methods=["GET", "POST"])
    def leave():
        database = get_database()
        if request.method == "POST":
            try:
                employee_id = parse_positive_id(request.form.get("employee_id"))
                leave_type = required_text(request.form.get("leave_type"), "Leave type")
                start_date = parse_date(request.form.get("start_date"), "Start date")
                end_date = parse_date(request.form.get("end_date"), "End date")
                reason = request.form.get("reason", "").strip()
                if end_date < start_date:
                    raise ValueError("End date must be on or after the start date.")
                if not database.execute(
                    "SELECT 1 FROM employees WHERE id = ? AND active = 1",
                    (employee_id,),
                ).fetchone():
                    raise ValueError("Select an active employee.")
                with database:
                    database.execute(
                        """
                        INSERT INTO leave_requests(
                            employee_id, leave_type, start_date, end_date, reason
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (employee_id, leave_type, start_date, end_date, reason),
                    )
                flash("Leave request submitted.", "success")
                return redirect(url_for("leave"))
            except (ValueError, sqlite3.IntegrityError) as error:
                flash(user_error(error), "error")
        return render_template(
            "leave.html",
            requests=database.execute(
                """
                SELECT l.*, e.first_name, e.last_name
                FROM leave_requests l
                JOIN employees e ON e.id = l.employee_id
                ORDER BY CASE l.status WHEN 'Pending' THEN 0 ELSE 1 END,
                         l.start_date DESC, l.id DESC
                """
            ).fetchall(),
            employees=database.execute(
                """
                SELECT id, first_name, last_name FROM employees
                WHERE active = 1 ORDER BY last_name, first_name
                """
            ).fetchall(),
            today=date.today().isoformat(),
        )

    @app.post("/leave/<int:request_id>/decision")
    def decide_leave(request_id):
        decision = request.form.get("decision", "")
        if decision not in ("Approved", "Rejected"):
            abort(400, description="Choose an allowed leave decision.")
        database = get_database()
        with database:
            cursor = database.execute(
                """
                UPDATE leave_requests SET status = ?
                WHERE id = ? AND status = 'Pending'
                """,
                (decision, request_id),
            )
        if cursor.rowcount:
            flash("Leave request {}.".format(decision.lower()), "success")
        else:
            flash("Pending leave request not found.", "error")
        return redirect(url_for("leave"))

    @app.route("/attendance", methods=["GET", "POST"])
    def attendance():
        database = get_database()
        if request.method == "POST":
            try:
                employee_id = parse_positive_id(request.form.get("employee_id"))
                work_date = parse_date(request.form.get("work_date"), "Work date")
                status = request.form.get("status", "")
                if status not in STATUSES:
                    raise ValueError("Choose a valid attendance status.")
                check_in = parse_time(request.form.get("check_in"), "Check-in")
                check_out = parse_time(request.form.get("check_out"), "Check-out")
                if check_in and check_out and check_out <= check_in:
                    raise ValueError("Check-out must be later than check-in.")
                if not database.execute(
                    "SELECT 1 FROM employees WHERE id = ? AND active = 1",
                    (employee_id,),
                ).fetchone():
                    raise ValueError("Select an active employee.")
                with database:
                    database.execute(
                        """
                        INSERT INTO attendance(
                            employee_id, work_date, status, check_in, check_out
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(employee_id, work_date) DO UPDATE SET
                            status = excluded.status,
                            check_in = excluded.check_in,
                            check_out = excluded.check_out
                        """,
                        (employee_id, work_date, status, check_in, check_out),
                    )
                flash("Attendance saved.", "success")
                return redirect(url_for("attendance"))
            except (ValueError, sqlite3.IntegrityError) as error:
                flash(user_error(error), "error")
        return render_template(
            "attendance.html",
            records=database.execute(
                """
                SELECT a.*, e.first_name, e.last_name
                FROM attendance a
                JOIN employees e ON e.id = a.employee_id
                ORDER BY a.work_date DESC, e.last_name, e.first_name
                LIMIT 200
                """
            ).fetchall(),
            employees=database.execute(
                """
                SELECT id, first_name, last_name FROM employees
                WHERE active = 1 ORDER BY last_name, first_name
                """
            ).fetchall(),
            today=date.today().isoformat(),
        )

    @app.route("/payroll", methods=["GET", "POST"])
    def payroll():
        database = get_database()
        if request.method == "POST":
            try:
                employee_id = parse_positive_id(request.form.get("employee_id"))
                period = parse_period(request.form.get("period"))
                base_cents = parse_money(request.form.get("base_pay"), "Base pay")
                bonus_cents = parse_money(request.form.get("bonus") or "0", "Bonus")
                deductions_cents = parse_money(
                    request.form.get("deductions") or "0", "Deductions"
                )
                if not database.execute(
                    "SELECT 1 FROM employees WHERE id = ? AND active = 1",
                    (employee_id,),
                ).fetchone():
                    raise ValueError("Select an active employee.")
                with database:
                    database.execute(
                        """
                        INSERT INTO payroll(
                            employee_id, period, base_cents, bonus_cents,
                            deductions_cents
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (employee_id, period, base_cents, bonus_cents, deductions_cents),
                    )
                flash("Payroll record added.", "success")
                return redirect(url_for("payroll"))
            except (ValueError, sqlite3.IntegrityError) as error:
                if isinstance(error, sqlite3.IntegrityError):
                    flash("A payroll record already exists for that employee and month.", "error")
                else:
                    flash(user_error(error), "error")
        return render_template(
            "payroll.html",
            records=database.execute(
                """
                SELECT p.*, e.first_name, e.last_name
                FROM payroll p
                JOIN employees e ON e.id = p.employee_id
                ORDER BY p.period DESC, e.last_name, e.first_name
                """
            ).fetchall(),
            employees=database.execute(
                """
                SELECT id, first_name, last_name, salary_cents FROM employees
                WHERE active = 1 ORDER BY last_name, first_name
                """
            ).fetchall(),
            current_period=date.today().strftime("%Y-%m"),
        )

    @app.post("/payroll/<int:payroll_id>/mark-paid")
    def mark_payroll_paid(payroll_id):
        database = get_database()
        with database:
            cursor = database.execute(
                "UPDATE payroll SET status = 'Paid' WHERE id = ? AND status = 'Draft'",
                (payroll_id,),
            )
        if cursor.rowcount:
            flash("Payroll record marked paid.", "success")
        else:
            flash("Draft payroll record not found.", "error")
        return redirect(url_for("payroll"))

    return app


def initialize_database(database_path):
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database_path) as database:
        database.execute("PRAGMA foreign_keys = ON")
        database.executescript(
            """
            CREATE TABLE IF NOT EXISTS departments (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY,
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                phone TEXT NOT NULL DEFAULT '',
                job_title TEXT NOT NULL,
                department_id INTEGER NOT NULL REFERENCES departments(id),
                hire_date TEXT NOT NULL,
                salary_cents INTEGER NOT NULL CHECK(salary_cents >= 0),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
            );
            CREATE TABLE IF NOT EXISTS leave_requests (
                id INTEGER PRIMARY KEY,
                employee_id INTEGER NOT NULL REFERENCES employees(id),
                leave_type TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK(status IN ('Pending', 'Approved', 'Rejected'))
            );
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY,
                employee_id INTEGER NOT NULL REFERENCES employees(id),
                work_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('Present', 'Remote', 'Sick', 'Vacation')),
                check_in TEXT,
                check_out TEXT,
                UNIQUE(employee_id, work_date)
            );
            CREATE TABLE IF NOT EXISTS payroll (
                id INTEGER PRIMARY KEY,
                employee_id INTEGER NOT NULL REFERENCES employees(id),
                period TEXT NOT NULL,
                base_cents INTEGER NOT NULL CHECK(base_cents >= 0),
                bonus_cents INTEGER NOT NULL DEFAULT 0 CHECK(bonus_cents >= 0),
                deductions_cents INTEGER NOT NULL DEFAULT 0 CHECK(deductions_cents >= 0),
                status TEXT NOT NULL DEFAULT 'Draft' CHECK(status IN ('Draft', 'Paid')),
                UNIQUE(employee_id, period)
            );
            CREATE INDEX IF NOT EXISTS idx_leave_status_start
                ON leave_requests(status, start_date);
            CREATE INDEX IF NOT EXISTS idx_attendance_work_date
                ON attendance(work_date);
            CREATE INDEX IF NOT EXISTS idx_payroll_period
                ON payroll(period);
            """
        )


def get_database():
    if "database" not in g:
        g.database = sqlite3.connect(current_app_database())
        g.database.row_factory = sqlite3.Row
        g.database.execute("PRAGMA foreign_keys = ON")
    return g.database


def current_app_database():
    from flask import current_app

    return current_app.config["DATABASE"]


def required_text(value, label):
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError("{} is required.".format(label))
    return cleaned


def parse_positive_id(value):
    try:
        parsed = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Select a valid employee.") from error
    if parsed <= 0:
        raise ValueError("Select a valid employee.")
    return parsed


def parse_date(value, label):
    try:
        parsed = date.fromisoformat((value or "").strip())
    except (TypeError, ValueError) as error:
        raise ValueError("{} must use YYYY-MM-DD format.".format(label)) from error
    return parsed.isoformat()


def parse_time(value, label):
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    try:
        return datetime.strptime(cleaned, "%H:%M").strftime("%H:%M")
    except ValueError as error:
        raise ValueError("{} must use 24-hour HH:MM format.".format(label)) from error


def parse_period(value):
    cleaned = (value or "").strip()
    try:
        return datetime.strptime(cleaned, "%Y-%m").strftime("%Y-%m")
    except ValueError as error:
        raise ValueError("Payroll month must use YYYY-MM format.") from error


def parse_money(value, label):
    try:
        amount = Decimal((value or "").strip())
    except (InvalidOperation, AttributeError) as error:
        raise ValueError("{} must be a valid amount.".format(label)) from error
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
        raise ValueError("{} must be non-negative with at most two decimal places.".format(label))
    return int(amount * 100)


def employee_form_data(form):
    first_name = required_text(form.get("first_name"), "First name")
    last_name = required_text(form.get("last_name"), "Last name")
    email = required_text(form.get("email"), "Email").lower()
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise ValueError("Enter a valid email address.")
    job_title = required_text(form.get("job_title"), "Job title")
    department_id = parse_positive_id(form.get("department_id"))
    hire_date = parse_date(form.get("hire_date"), "Hire date")
    salary_cents = parse_money(form.get("salary"), "Annual salary")
    return (
        first_name, last_name, email, (form.get("phone") or "").strip(),
        job_title, department_id, hire_date, salary_cents,
    )


def user_error(error):
    if isinstance(error, sqlite3.IntegrityError):
        message = str(error).lower()
        if "employees.email" in message or "unique constraint failed: employees.email" in message:
            return "An employee with that email already exists."
        if "foreign key constraint failed" in message:
            return "The selected department or employee no longer exists."
    return str(error)


if __name__ == "__main__":
    app = create_app()
    print("HR Manager available at http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
