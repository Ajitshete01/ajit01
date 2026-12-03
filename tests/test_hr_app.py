import tempfile
import unittest
from pathlib import Path

from hr_app import create_app


class HRAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database_path = Path(self.temp_dir.name) / "test.sqlite3"
        self.app = create_app(database_path)
        self.app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = self.app.test_client()
        self.csrf_token = self._csrf_token()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _csrf_token(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as session:
            return session["csrf_token"]

    def _post(self, path, data):
        return self.client.post(path, data={"csrf_token": self.csrf_token, **data})

    def _create_department(self, name="Engineering"):
        response = self._post("/departments", {"name": name, "description": "Product team"})
        self.assertEqual(response.status_code, 302)

    def _create_employee(self, email="alex@example.com"):
        self._create_department()
        response = self._post(
            "/employees/new",
            {
                "first_name": "Alex",
                "last_name": "Rivera",
                "email": email,
                "phone": "555-0101",
                "job_title": "Engineer",
                "department_id": "1",
                "hire_date": "2025-01-15",
                "salary": "84000.00",
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_dashboard_and_sections_render(self):
        for path in ("/", "/employees", "/departments", "/leave", "/attendance", "/payroll"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)

    def test_post_requires_csrf_token(self):
        response = self.client.post("/departments", data={"name": "Engineering"})
        self.assertEqual(response.status_code, 400)

    def test_employee_creation_requires_department(self):
        response = self._post(
            "/employees/new",
            {
                "first_name": "Alex",
                "last_name": "Rivera",
                "email": "alex@example.com",
                "job_title": "Engineer",
                "department_id": "1",
                "hire_date": "2025-01-15",
                "salary": "84000",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Create a department before adding employees", response.data)

    def test_duplicate_email_is_rejected(self):
        self._create_employee()
        response = self._post(
            "/employees/new",
            {
                "first_name": "Alex",
                "last_name": "Rivera",
                "email": "alex@example.com",
                "job_title": "Engineer",
                "department_id": "1",
                "hire_date": "2025-01-15",
                "salary": "84000",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"already exists", response.data)

    def test_leave_date_range_validation(self):
        self._create_employee()
        response = self._post(
            "/leave",
            {
                "employee_id": "1",
                "leave_type": "Annual leave",
                "start_date": "2025-06-10",
                "end_date": "2025-06-09",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"End date must be on or after", response.data)

    def test_attendance_upserts_employee_date(self):
        self._create_employee()
        values = {
            "employee_id": "1",
            "work_date": "2025-08-01",
            "status": "Present",
            "check_in": "09:00",
            "check_out": "17:00",
        }
        self.assertEqual(self._post("/attendance", values).status_code, 302)
        values["status"] = "Remote"
        self.assertEqual(self._post("/attendance", values).status_code, 302)
        response = self.client.get("/attendance")
        self.assertEqual(response.data.count(b"2025-08-01"), 1)
        self.assertIn(b"Remote", response.data)

    def test_invalid_payroll_month_is_rejected(self):
        self._create_employee()
        response = self._post(
            "/payroll",
            {
                "employee_id": "1",
                "period": "2025-13",
                "base_pay": "7000",
                "bonus": "0",
                "deductions": "0",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Payroll month must use YYYY-MM", response.data)


if __name__ == "__main__":
    unittest.main()
