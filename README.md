# PeopleDesk HR

A local-first HR web app built with Python, Flask, and SQLite. It includes an employee directory, departments, leave requests, attendance, and manually entered payroll records.

## Run locally

1. Install Python 3.10 or later.
2. From this folder, install dependencies:

   ```powershell
   py -m pip install -r requirements.txt
   ```

3. Start the server:

   ```powershell
   py hr_app.py
   ```

4. Open <http://127.0.0.1:5000>.

The app creates `hr_data.sqlite3` in this folder on first run. It binds to localhost and is intended for local use, not public deployment. The database contains sensitive employee information; protect and back it up accordingly.

Payroll stores amounts and marks records as paid; it does not calculate taxes, benefits, or statutory deductions.
