import base64
import binascii
import hashlib
import hmac
import html
import json
import math
import posixpath
import secrets
import sqlite3
import re
import os
import threading
import time
import urllib.error
import urllib.request

from contextlib import contextmanager
from datetime import date, datetime
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit


# =========================================================
# PATH CONFIGURATION
# =========================================================

APP_DIR = Path(__file__).resolve().parent


def find_html_root(start_dir):
    """Locate the HTML directory by finding the actual login page."""

    candidates = [
        start_dir / "HTML",
        start_dir.parent / "HTML",
        start_dir / "app" / "HTML",
        start_dir.parent / "app" / "HTML",
    ]

    for folder in candidates:
        login_page = folder / "Login&Signup_HTML" / "index.html"

        if login_page.is_file():
            return folder.resolve()

    search_roots = [start_dir, start_dir.parent]
    visited = set()

    for root in search_roots:
        if not root.exists():
            continue

        try:
            for login_page in root.rglob("index.html"):
                try:
                    if not login_page.is_file():
                        continue

                    if login_page.parent.name.casefold() != "login&signup_html":
                        continue

                    html_root = login_page.parent.parent

                    present_folders = {
                        item.name.casefold()
                        for item in html_root.iterdir()
                        if item.is_dir()
                    }

                    if (
                        "admin_html" in present_folders
                        and "developer_html" in present_folders
                    ):
                        return html_root.resolve()

                    if html_root not in visited:
                        visited.add(html_root)
                        return html_root.resolve()

                except (OSError, PermissionError):
                    continue

        except (OSError, PermissionError):
            continue

    raise FileNotFoundError(
        "Could not locate the login page.\n"
        "Expected: HTML/Login&Signup_HTML/index.html\n"
        f"Search started from: {start_dir}\n"
        f"Also searched parent: {start_dir.parent}"
    )


HTML_DIR = find_html_root(APP_DIR)
PROJECT_ROOT = HTML_DIR.parent


def load_local_env():
    """Load KEY=VALUE pairs from an optional local .env file."""

    for env_path in (PROJECT_ROOT / ".env", APP_DIR / ".env"):

        if not env_path.is_file():
            continue

        try:
            lines = env_path.read_text(encoding="utf-8").splitlines()

        except OSError:
            continue

        for raw_line in lines:
            line = raw_line.strip()

            if not line or line.startswith("#") or "=" not in line:
                continue

            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'\"")

            if key and key not in os.environ:
                os.environ[key] = value


load_local_env()

# The AI guide lives in its own module (ai_guide.py) so its prompt and
# settings can be edited separately. Imported after load_local_env() so
# GEMINI_MODEL from the .env file is applied.
from ai_guide import (
    AI_MAX_HISTORY_MESSAGES,
    AI_MAX_MESSAGE_CHARS,
    AI_MAX_REQUEST_BYTES,
    AI_MODEL,
    AIError,
    ai_api_key,
    ai_inline_image,
    run_ai_guide,
)

LOGIN_DIR = HTML_DIR / "Login&Signup_HTML"
ADMIN_DIR = HTML_DIR / "Admin_HTML"
DEVELOPER_DIR = HTML_DIR / "Developer_HTML"
USER_DIR = HTML_DIR / "Normal_User_HTML"
WORKER_DIR = HTML_DIR / "Worker_HTML"
SCHOLARSHIP_DIR = HTML_DIR / "Scholarships"

database_candidates = [
    APP_DIR / "Scholarship_Database.db",
    PROJECT_ROOT / "Scholarship_Database.db",
]

DATABASE_PATH = next(
    (path for path in database_candidates if path.is_file()),
    APP_DIR / "Scholarship_Database.db",
)

dummy_acc_candidates = [
    APP_DIR / "Dummy_Acc.db",
    PROJECT_ROOT / "Dummy_Acc.db",
]

DUMMY_ACC_PATH = next(
    (path for path in dummy_acc_candidates if path.is_file()),
    APP_DIR / "Dummy_Acc.db",
)

schema_candidates = [
    APP_DIR / "schema.sql",
    PROJECT_ROOT / "schema.sql",
]

SCHEMA_PATH = next(
    (path for path in schema_candidates if path.is_file()),
    APP_DIR / "schema.sql",
)

# Uploaded application documents stay in the workspace so the database
# stores only their link (TEXT) instead of the file contents (BLOB).
APPLICATION_IMAGE_DIR = PROJECT_ROOT / "Images" / "Application_Images"
APPLICATION_IMAGE_URL = "/Images/Application_Images"

HOST = "127.0.0.1"
PORT = 8000

SERVER_STARTED_AT = time.time()

# Maintenance mode lives in System_Settings as one JSON value.
MAINTENANCE_SETTING_KEY = "maintenance"
DEFAULT_MAINTENANCE_MESSAGE = (
    "The student portal is under maintenance. Please try again later."
)
MAX_MAINTENANCE_MESSAGE = 500

# Student and staff areas paused while maintenance mode is on.
# Administrators keep full access so they can switch it off again.
MAINTENANCE_BLOCKED_GET_PREFIXES = (
    "/landuser",
    "/dashboard",
    "/worker",
    "/register",
    "/scholarships/",
)

MAINTENANCE_BLOCKED_POST_ROUTES = {
    "/register",
    "/api/scholarships/admin-scholar",
    "/api/scholarships/other-relatives",
    "/api/scholarships/sports-athletics",
    "/api/scholarships/unifast",
    "/api/scholarships/working-scholar",
    "/api/scholarships/academic-scholar",
    "/api/ai/chat",
    "/api/password-reset/verify",
    "/api/messages",
}

PASSWORD_HASH_ITERATIONS = 600_000
MAX_FORM_BYTES = 16_384

# Admin Scholar application limits.
# The ID file is sent as base64 inside JSON (about 4/3 of its size).
MAX_ID_FILE_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_FORM_BYTES = 3_200_000

# Excel-based approval: a small workbook sent as base64 inside JSON.
MAX_EXCEL_APPROVE_BYTES = 5 * 1024 * 1024
MAX_EXCEL_APPROVE_FORM_BYTES = 7_000_000
MAX_YEARS_OF_SERVICE = 60
MAX_ADMIN_SCHOLAR_APPLICANTS = 2
MAX_OTHER_RELATIVE_APPLICANTS = 1
MAX_DEPENDENT_SLOT = MAX_ADMIN_SCHOLAR_APPLICANTS

ALLOWED_RELATIONSHIPS = {"Son", "Daughter", "Spouse", "Sibling", "Other"}
MEMO_REFERENCE_PATTERN = re.compile(r"[A-Za-z0-9 ./_#-]{1,60}")

ADMIN_SCHOLAR_DDL = """
CREATE TABLE IF NOT EXISTS Admin_Scholar (
    SA_ID                  INTEGER PRIMARY KEY AUTOINCREMENT,
    U_ID                   INTEGER,
    employee_id            TEXT,
    years_of_service       INTEGER,
    dependent_relationship TEXT,
    dependent_slot_number  INTEGER,
    memo_reference         TEXT,
    employee_id_link       TEXT,
    status                 TEXT    DEFAULT 'Pending',
    application_date       TEXT    DEFAULT CURRENT_TIMESTAMP
)
"""

# Sports and Athletics application.
# The table name contains "&", so it is always quoted in SQL.
SPORTS_SCHOLAR_DDL = """
CREATE TABLE IF NOT EXISTS "Sport&Ath_Scholar" (
    SS_ID                    INTEGER PRIMARY KEY AUTOINCREMENT,
    U_ID                     INTEGER REFERENCES "User" (U_ID),
    sport_type               TEXT,
    competition_level        TEXT,
    is_active_varsity        INTEGER DEFAULT 0,
    unexcused_absences_count INTEGER DEFAULT 0,
    term_average_grade       REAL,
    certificate_link         TEXT,
    status                   TEXT    DEFAULT 'Pending',
    application_date         TEXT    DEFAULT CURRENT_TIMESTAMP
)
"""

# Letters, spaces and . & ' / - (matches the Sports page validation).
SPORT_TYPE_PATTERN = re.compile(r"[A-Za-z][A-Za-z .&'/-]{1,59}")
MAX_UNEXCUSED_ABSENCES = 100
MIN_TERM_GRADE = 1.0
MAX_TERM_GRADE = 5.0

# Accepted spellings (lowercase) -> value saved in the database.
COMPETITION_LEVELS = {
    "national": "National",
    "regional": "Regional",
    "provincial": "Provincial",
    "municipal": "Municipal",
    "selected player": "Selected Player",
    "selected players": "Selected Player",
    "municipal or selected players": "Municipal",
}

# UniFAST application.
# Each uploaded document is stored under Images/Application_Images and
# its link is saved in its own TEXT column.
UNIFAST_SCHOLAR_DDL = """
CREATE TABLE IF NOT EXISTS UniFast_Scholar (
    SU_ID                    INTEGER PRIMARY KEY AUTOINCREMENT,
    U_ID                     INTEGER REFERENCES "User" (U_ID),
    qualifying_batch         TEXT,
    is_4ps_member            INTEGER DEFAULT 0,
    monthly_household_income REAL,
    student_classification   TEXT,
    form_138_link            TEXT,
    good_moral_link          TEXT,
    birth_cert_link          TEXT,
    four_ps_id_link          TEXT,
    itr_link                 TEXT,
    status                   TEXT    DEFAULT 'Pending',
    application_date         TEXT    DEFAULT CURRENT_TIMESTAMP
)
"""

# Five documents of up to 2 MB each, sent as base64 inside JSON.
MAX_UNIFAST_FORM_BYTES = 14_500_000
MAX_HOUSEHOLD_INCOME = 10_000_000

# Letters, numbers, spaces and . / - (for example "2026-2027").
QUALIFYING_BATCH_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ./-]{1,39}")

# Accepted spellings (lowercase) -> value saved in the database.
STUDENT_CLASSIFICATIONS = {
    "incoming freshman": "Incoming Freshman",
    "freshman": "Incoming Freshman",
    "continuing student": "Continuing Student",
    "continuing": "Continuing Student",
    "transferee": "Transferee",
}

# Working Scholar application.
# Each uploaded document is stored under Images/Application_Images and
# its link is saved in its own TEXT column.
WORKING_SCHOLAR_DDL = """
CREATE TABLE IF NOT EXISTS Working_Scholar (
    SW_ID                    INTEGER PRIMARY KEY AUTOINCREMENT,
    U_ID                     INTEGER REFERENCES "User" (U_ID),
    general_weighted_average REAL,
    has_failing_grades       INTEGER DEFAULT 0,
    assigned_office          TEXT,
    is_driver                INTEGER DEFAULT 0,
    school_id_link           TEXT,
    drivers_license_link     TEXT,
    id_picture_link          TEXT,
    grades_link              TEXT,
    study_load_link          TEXT,
    status                   TEXT    DEFAULT 'Pending',
    application_date         TEXT    DEFAULT CURRENT_TIMESTAMP
)
"""

# Five documents of up to 2 MB each, sent as base64 inside JSON.
MAX_WORKING_FORM_BYTES = 14_500_000
MIN_GWA = 1.0
MAX_GWA = 5.0

# Letters, numbers, spaces and . , & ' / ( ) - (matches the Working Scholar page).
OFFICE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .,&'/()-]{1,59}")

# Academic Scholarship application.
# The grades document is stored under Images/Application_Images and its
# link is saved in the grades_link column.
ACADEMIC_SCHOLAR_DDL = """
CREATE TABLE IF NOT EXISTS Academic_Scholar (
    SAA_ID               INTEGER PRIMARY KEY AUTOINCREMENT,
    U_ID                 INTEGER REFERENCES "User" (U_ID),
    current_term_gwa     REAL,
    lowest_subject_grade REAL,
    enrolled_units       INTEGER,
    renewal_term         TEXT,
    grades_link          TEXT,
    status               TEXT    DEFAULT 'Pending',
    application_date     TEXT    DEFAULT CURRENT_TIMESTAMP
)
"""

# Other Relatives (Tuition Fee Discount) application.
OTHER_RELATIVE_DDL = """
CREATE TABLE IF NOT EXISTS Other_Relative (
    SO_ID                  INTEGER PRIMARY KEY AUTOINCREMENT,
    U_ID                   INTEGER REFERENCES "User" (U_ID),
    employee_id            TEXT,
    years_of_service       INTEGER,
    relative_relationship  TEXT,
    employee_id_link       TEXT,
    status                 TEXT    DEFAULT 'Pending',
    application_date       TEXT    DEFAULT CURRENT_TIMESTAMP
)
"""

# Accepted relationship values for the Other Relatives form.
ALLOWED_OTHER_RELATIONSHIPS = {"Nephew", "Niece", "First Cousin", "Other"}

# Admin announcements shown on the student Announcement page.
ANNOUNCEMENT_DDL = """
CREATE TABLE IF NOT EXISTS Announcement (
    A_ID       INTEGER PRIMARY KEY AUTOINCREMENT,
    A_Title    TEXT NOT NULL,
    A_Body     TEXT NOT NULL,
    A_Author   TEXT,
    A_Audience TEXT DEFAULT 'All',
    A_Created  TEXT DEFAULT CURRENT_TIMESTAMP
)
"""

MAX_ANNOUNCEMENT_TITLE = 120
MAX_ANNOUNCEMENT_BODY = 2000

# Persistent session storage so sessions survive server restarts.
SESSION_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS Portal_Sessions (
    token       TEXT PRIMARY KEY,
    session_type TEXT NOT NULL,
    value       TEXT NOT NULL,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP
)
"""

# Append-only, real-time log of admin decisions on applications.
ADMIN_DECISION_LOG_DDL = """
CREATE TABLE IF NOT EXISTS Admin_Decision_Log (
    D_ID        INTEGER PRIMARY KEY AUTOINCREMENT,
    D_Time      TEXT DEFAULT CURRENT_TIMESTAMP,
    Admin_Role  TEXT,
    Student_SID TEXT,
    Program     TEXT,
    Old_Status  TEXT,
    New_Status  TEXT,
    Source      TEXT
)
"""

# Portal-wide key/value settings (maintenance mode and friends).
SYSTEM_SETTINGS_DDL = """
CREATE TABLE IF NOT EXISTS System_Settings (
    setting_key   TEXT PRIMARY KEY,
    setting_value TEXT,
    updated_at    TEXT DEFAULT CURRENT_TIMESTAMP
)
"""

# Audit trail for maintenance mode changes and maintenance actions.
MAINTENANCE_LOG_DDL = """
CREATE TABLE IF NOT EXISTS Maintenance_Log (
    L_ID    INTEGER PRIMARY KEY AUTOINCREMENT,
    L_Time  TEXT DEFAULT CURRENT_TIMESTAMP,
    Actor   TEXT,
    Action  TEXT,
    Details TEXT
)
"""

# Direct messages between workers and students for one application.
PRIVATE_MESSAGE_DDL = """
CREATE TABLE IF NOT EXISTS Private_Message (
    PM_ID              INTEGER PRIMARY KEY AUTOINCREMENT,
    PM_Student_ID      INTEGER NOT NULL,
    PM_Worker_ID       INTEGER NOT NULL,
    PM_Worker_Name     TEXT,
    PM_Program         TEXT NOT NULL,
    PM_Sender          TEXT NOT NULL,
    PM_Body            TEXT NOT NULL,
    PM_Attachment_URL  TEXT,
    PM_Attachment_Name TEXT,
    PM_Worker_Read     INTEGER DEFAULT 0,
    PM_Created         TEXT DEFAULT CURRENT_TIMESTAMP
)
"""

MAX_MESSAGE_BODY = 1000
MAX_MESSAGE_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_MESSAGE_FORM_BYTES = 15_000_000

# Old BLOB document columns -> new TEXT link columns.
# Used once to move existing uploads into Images/Application_Images.
DOCUMENT_LINK_MIGRATIONS = (
    (
        "Admin_Scholar",
        "admin",
        ADMIN_SCHOLAR_DDL,
        (("employee_id_blob", "employee_id_link"),),
    ),
    (
        "Other_Relative",
        "relative",
        OTHER_RELATIVE_DDL,
        (("employee_id_blob", "employee_id_link"),),
    ),
    (
        'Sport&Ath_Scholar',
        "sports",
        SPORTS_SCHOLAR_DDL,
        (("certificate_blob", "certificate_link"),),
    ),
    (
        "UniFast_Scholar",
        "unifast",
        UNIFAST_SCHOLAR_DDL,
        (
            ("form_138_blob", "form_138_link"),
            ("good_moral_blob", "good_moral_link"),
            ("birth_cert_blob", "birth_cert_link"),
            ("four_ps_id_blob", "four_ps_id_link"),
            ("itr_blob", "itr_link"),
        ),
    ),
    (
        "Working_Scholar",
        "working",
        WORKING_SCHOLAR_DDL,
        (
            ("school_id_blob", "school_id_link"),
            ("drivers_license_blob", "drivers_license_link"),
            ("id_picture_blob", "id_picture_link"),
            ("grades_blob", "grades_link"),
            ("study_load_blob", "study_load_link"),
        ),
    ),
    (
        "Academic_Scholar",
        "academic",
        ACADEMIC_SCHOLAR_DDL,
        (("grades_blob", "grades_link"),),
    ),
)

# One document of up to 2 MB, sent as base64 inside JSON.
MAX_ACADEMIC_FORM_BYTES = 3_200_000
MAX_PROGRAM_GWA = 1.8
MAX_ENROLLED_UNITS = 36

# "1st Semester 2026-2027", "2nd Semester 2026-2027" or "Summer 2026-2027".
RENEWAL_TERM_PATTERN = re.compile(
    r"(1st Semester|2nd Semester|Summer) (\d{4})-(\d{4})"
)


# Grantee records shown on the Worker / Admin dashboards.
# One entry per scholarship application table. "details" lists the
# columns shown in the "View" dialog; "documents" lists the uploaded
# file links opened from that dialog.
GRANTEE_SOURCES = (
    {
        "code": "admin",
        "table": "Admin_Scholar",
        "id_column": "SA_ID",
        "program": "Employee's Dependents Scholarship",
        "details": (
            ("employee_id", "Employee ID"),
            ("years_of_service", "Years of Service"),
            ("dependent_relationship", "Dependent Relationship"),
            ("dependent_slot_number", "Dependent Slot"),
            ("memo_reference", "Memo Reference"),
        ),
        "documents": (
            ("employee_id_link", "Employee ID"),
        ),
    },
    {
        "code": "relative",
        "table": "Other_Relative",
        "id_column": "SO_ID",
        "program": "Tuition Fee Discount for Other Relatives",
        "details": (
            ("employee_id", "Employee ID"),
            ("years_of_service", "Years of Service"),
            ("relative_relationship", "Relationship"),
        ),
        "documents": (
            ("employee_id_link", "Employee ID"),
        ),
    },
    {
        "code": "sports",
        "table": "Sport&Ath_Scholar",
        "id_column": "SS_ID",
        "program": "Sports and Athletics Scholarship",
        "details": (
            ("sport_type", "Sport"),
            ("competition_level", "Competition Level"),
            ("is_active_varsity", "Active Varsity Member"),
            ("unexcused_absences_count", "Unexcused Absences"),
            ("term_average_grade", "Term Average Grade"),
        ),
        "documents": (
            ("certificate_link", "Certificate"),
        ),
    },
    {
        "code": "unifast",
        "table": "UniFast_Scholar",
        "id_column": "SU_ID",
        "program": "UniFAST Scholarship",
        "details": (
            ("qualifying_batch", "Qualifying Batch"),
            ("student_classification", "Student Classification"),
            ("is_4ps_member", "4Ps Member"),
            ("monthly_household_income", "Monthly Household Income"),
        ),
        "documents": (
            ("form_138_link", "Form 138"),
            ("good_moral_link", "Good Moral Certificate"),
            ("birth_cert_link", "Birth Certificate"),
            ("four_ps_id_link", "4Ps ID"),
            ("itr_link", "Income Tax Return"),
        ),
    },
    {
        "code": "working",
        "table": "Working_Scholar",
        "id_column": "SW_ID",
        "program": "Working Scholar Program",
        "details": (
            ("general_weighted_average", "General Weighted Average"),
            ("has_failing_grades", "Has Failing Grades"),
            ("assigned_office", "Assigned Office"),
            ("is_driver", "Driver"),
        ),
        "documents": (
            ("school_id_link", "School ID"),
            ("drivers_license_link", "Driver's License"),
            ("id_picture_link", "ID Picture"),
            ("grades_link", "Grades"),
            ("study_load_link", "Study Load"),
        ),
    },
    {
        "code": "academic",
        "table": "Academic_Scholar",
        "id_column": "SAA_ID",
        "program": "Academic Scholarship Program",
        "details": (
            ("current_term_gwa", "Current Term GWA"),
            ("lowest_subject_grade", "Lowest Subject Grade"),
            ("enrolled_units", "Enrolled Units"),
            ("renewal_term", "Term"),
        ),
        "documents": (
            ("grades_link", "Grades"),
        ),
    },
)

YES_NO_COLUMNS = {
    "is_active_varsity",
    "has_failing_grades",
    "is_driver",
    "is_4ps_member",
}

# Announcement audience: every student, or one scholarship program.
ANNOUNCEMENT_AUDIENCES = ("All",) + tuple(
    source["program"] for source in GRANTEE_SOURCES
)


# Status workflow. New status -> (statuses it may be changed from, message
# shown when the application is in any other status).
#
#   Pending --(worker)--> Eligible --(admin)--> Approved --(admin)--> Halted
#   Pending --(worker)--> Incomplete --(student resubmits)--> Pending
#   Pending / Eligible --(admin)--> Rejected
STATUS_TRANSITIONS = {
    "Incomplete": (
        ("pending",),
        "Only pending applications can be marked as Incomplete.",
    ),
    "Eligible": (
        ("pending",),
        "Only pending applications can be marked as Eligible.",
    ),
    "Approved": (
        ("eligible",),
        "Only eligible applications can be approved. A worker must mark "
        "the application as Eligible first.",
    ),
    "Rejected": (
        ("pending", "eligible"),
        "Only pending or eligible applications can be rejected. Approved "
        "grantees can be halted instead.",
    ),
    "Halted": (
        ("approved",),
        "Only approved grantees can be halted.",
    ),
}


def format_grantee_detail(column, value):
    """Turn a database value into display text for the details dialog."""

    if value is None or value == "":
        return "-"

    if column in YES_NO_COLUMNS:
        return "Yes" if value else "No"

    if column == "monthly_household_income":
        try:
            return f"PHP {float(value):,.2f}"
        except (TypeError, ValueError):
            return str(value)

    if isinstance(value, float):
        return f"{value:.2f}"

    return str(value)


def calculate_age(dob_val):
    """Calculate current age continuously from date of birth."""
    if not dob_val:
        return None
    dob_str = str(dob_val).strip()
    if not dob_str:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            dob = datetime.strptime(dob_str, fmt).date()
            today = date.today()
            age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            return age if age >= 0 else None
        except ValueError:
            continue
    return None


def load_student_lookup():
    """Map uppercase school ID -> student info dict from Dummy_Acc.db."""

    lookup = {}

    if not DUMMY_ACC_PATH.is_file():
        return lookup

    try:
        connection = sqlite3.connect(str(DUMMY_ACC_PATH), timeout=5)

        try:
            rows = connection.execute(
                """
                SELECT Student_School_ID, F_name, M_name, L_name, Date_of_Birth
                FROM Students
                """
            ).fetchall()

        finally:
            connection.close()

    except sqlite3.Error as error:
        print("Student name lookup error:", error)
        return lookup

    for school_id, first, middle, last, dob in rows:
        key = str(school_id or "").strip().upper()

        if not key:
            continue

        name = " ".join(
            str(part).strip()
            for part in (first, middle, last)
            if part and str(part).strip()
        )

        dob_str = str(dob).strip() if dob else ""
        lookup[key] = {
            "name": name or key,
            "dob": dob_str,
            "age": calculate_age(dob_str),
        }

    return lookup


def load_worker_lookup():
    """Map uppercase Worker IDs to their local dummy profile records."""

    lookup = {}

    if not DUMMY_ACC_PATH.is_file():
        return lookup

    try:
        connection = sqlite3.connect(str(DUMMY_ACC_PATH), timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """
                SELECT Worker_School_ID, L_name, F_name, M_name, Sex,
                       Date_of_Birth, Address, Contact, Gmail
                FROM Workers
                """
            ).fetchall()
        finally:
            connection.close()

    except sqlite3.Error as error:
        print("Worker dummy-data lookup error:", error)
        return lookup

    for row in rows:
        key = str(row["Worker_School_ID"] or "").strip().upper()
        if key:
            lookup[key] = {
                "L_name": row["L_name"] or "",
                "F_name": row["F_name"] or "",
                "M_name": row["M_name"] or "",
                "Sex": row["Sex"] or "",
                "Date_of_Birth": row["Date_of_Birth"] or "",
                "Address": row["Address"] or "",
                "Contact": row["Contact"] or "",
                "Gmail": row["Gmail"] or "",
            }

    return lookup


def collect_grantee_records():
    """Read every scholarship application as a list of dictionaries.

    Records are read directly from the scholarship tables (Admin_Scholar,
    Other_Relative, Sport&Ath_Scholar, UniFast_Scholar, Working_Scholar and
    Academic_Scholar) and joined with "User" to get the student's school ID.
    Raises sqlite3.Error when the grantees database cannot be read at all.
    """

    grantees = []
    student_lookup = load_student_lookup()

    with database_connection() as connection:
        unread_replies = {}

        try:
            for pm_student_id, pm_program, unread_count in connection.execute(
                """
                SELECT PM_Student_ID, PM_Program, COUNT(*)
                FROM Private_Message
                WHERE LOWER(PM_Sender) = 'student'
                  AND COALESCE(PM_Worker_Read, 0) = 0
                GROUP BY PM_Student_ID, PM_Program
                """
            ).fetchall():
                if pm_student_id is not None and pm_program:
                    unread_replies[(int(pm_student_id), str(pm_program))] = int(unread_count)
        except sqlite3.Error:
            unread_replies = {}

        table_names = {
            row[0].casefold(): row[0]
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            ).fetchall()
        }

        for source in GRANTEE_SOURCES:
            actual_table = table_names.get(source["table"].casefold())

            if actual_table is None:
                print(
                    "Grantees: table not found, skipping:",
                    source["table"],
                )
                continue

            detail_columns = [
                column for column, _label in source["details"]
            ]

            document_columns = [
                column for column, _label in source["documents"]
            ]

            select_columns = ", ".join(
                f't."{column}"'
                for column in detail_columns + document_columns
            )

            # Table and column names come from the constants above,
            # never from user input.
            query = (
                f't."{source["id_column"]}", t.U_ID, u.U_SID, '
                f't.status, t.application_date, {select_columns}'
            )

            try:
                rows = connection.execute(
                    f'SELECT {query} '
                    f'FROM "{actual_table}" AS t '
                    'LEFT JOIN "User" AS u ON u.U_ID = t.U_ID'
                ).fetchall()

            except sqlite3.Error as error:
                print(
                    "Grantees: could not read",
                    source["table"],
                    "-",
                    error,
                )
                continue

            detail_count = len(detail_columns)

            for row in rows:
                record_id, user_id, school_id, status, applied_on = row[:5]
                values = row[5:5 + detail_count]
                document_values = row[5 + detail_count:]

                status_text = str(status or "").strip() or "Pending"

                student_id = school_id or "-"
                student_info = student_lookup.get((school_id or "").strip().upper())

                if isinstance(student_info, dict):
                    student_name = student_info.get("name") or student_id
                    student_age = student_info.get("age")
                    student_dob = student_info.get("dob")
                elif isinstance(student_info, str):
                    student_name = student_info
                    student_age = None
                    student_dob = None
                else:
                    student_name = student_id
                    student_age = None
                    student_dob = None

                details = [
                    {
                        "label": label,
                        "value": format_grantee_detail(column, value),
                    }
                    for (column, label), value in zip(
                        source["details"],
                        values,
                    )
                ]

                documents = [
                    {"label": label, "url": str(link)}
                    for (_column, label), link in zip(
                        source["documents"],
                        document_values,
                    )
                    if link
                    and str(link).startswith(
                        APPLICATION_IMAGE_URL + "/"
                    )
                ]

                unread_count = (
                    unread_replies.get((int(user_id), source["program"]), 0)
                    if user_id is not None
                    else 0
                )

                grantees.append(
                    {
                        # Unique across tables (SA_ID 1 and SS_ID 1
                        # would otherwise clash in the dashboard).
                        "id": f'{source["code"]}-{record_id}',
                        "name": student_name,
                        "student_name": student_name,
                        "studentId": student_id,
                        "school_id": student_id,
                        "age": student_age,
                        "date_of_birth": student_dob,
                        "program": source["program"],
                        "status": status_text,
                        "applicationDate": applied_on or "",
                        "unreadMessageCount": unread_count,
                        "hasUnreadReply": unread_count > 0,
                        "details": details,
                        "documents": documents,
                    }
                )

    # Newest applications first.
    grantees.sort(
        key=lambda record: (record["applicationDate"], record["id"]),
        reverse=True,
    )

    return grantees


def excel_status_decisions(workbook_bytes):
    """Return {student ID (lowercase): "Approved"|"Rejected"}.

    The uploaded workbook must contain a Student ID column and a
    Status column; the header row is located within the first ten
    rows so the generated export can be edited in place. Only
    "Approved" and "Rejected" rows produce a decision. Returns None
    when the file cannot be read as an Excel workbook.
    """

    try:
        import io

        from openpyxl import load_workbook

        workbook = load_workbook(
            io.BytesIO(workbook_bytes),
            read_only=True,
            data_only=True,
        )
    except Exception:
        return None

    try:
        sheet = workbook.worksheets[0]
        rows = []

        for row in sheet.iter_rows(values_only=True):
            rows.append(row)

            if len(rows) >= 20000:
                break

    finally:
        workbook.close()

    def normalize(value):
        text = "" if value is None else str(value)
        return re.sub(r"[^a-z0-9]", "", text.casefold())

    id_headers = {"studentid", "schoolid"}
    id_column = None
    status_column = None
    header_index = None

    for index, row in enumerate(rows[:10]):
        for position, value in enumerate(row):
            name = normalize(value)

            if id_column is None and name in id_headers:
                id_column = position

            if status_column is None and name == "status":
                status_column = position

        if id_column is not None and status_column is not None:
            header_index = index
            break

    if header_index is None:
        return {}

    decisions = {}

    for row in rows[header_index + 1:]:
        status = row[status_column] if status_column < len(row) else None
        cell = row[id_column] if id_column < len(row) else None

        if status is None or cell is None:
            continue

        target = str(status).strip().casefold()

        if target not in {"approved", "rejected"}:
            continue

        if isinstance(cell, float) and cell.is_integer():
            student_id = str(int(cell))
        else:
            student_id = str(cell).strip()

        key = student_id.casefold()

        if student_id and key not in decisions:
            decisions[key] = "Approved" if target == "approved" else "Rejected"

    return decisions


def student_program_names(connection, user_id):
    """Return the programs the user has an active application in.

    "Active" means Pending, Eligible or Approved, in ANY scholarship table.
    A Rejected application does not count, so the student may apply again.
    """

    table_names = {
        row[0].casefold(): row[0]
        for row in connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()
    }

    programs = []

    for source in GRANTEE_SOURCES:
        actual_table = table_names.get(source["table"].casefold())

        if actual_table is None:
            continue

        # Table names come from GRANTEE_SOURCES, never from user input.
        row = connection.execute(
            f"""
            SELECT 1
            FROM "{actual_table}"
            WHERE U_ID = ?
              AND LOWER(COALESCE(status, 'pending'))
                  IN ('pending', 'eligible', 'approved')
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()

        if row:
            programs.append(source["program"])

    return programs


def find_active_application(connection, user_id):
    """Return the program name of the user's active application, or None."""

    programs = student_program_names(connection, user_id)

    return programs[0] if programs else None


def get_grantee_source(code):
    """Return the GRANTEE_SOURCES entry with the given record code."""

    return next(
        (item for item in GRANTEE_SOURCES if item["code"] == code),
        None,
    )


def find_incomplete_application(user_id, source):
    """Return the student's latest Incomplete row for one program.

    The result includes the application id and every document link column,
    so a resubmission can keep existing files when no replacement is
    uploaded. Returns None when the student has nothing to edit.
    """

    link_columns = [column for column, _label in source["documents"]]

    with database_connection() as connection:
        table_names = {
            row[0].casefold(): row[0]
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            ).fetchall()
        }

        actual_table = table_names.get(source["table"].casefold())

        if actual_table is None:
            return None

        columns = ", ".join(
            f'"{column}"'
            for column in [source["id_column"]] + link_columns
        )

        # Table and column names come from GRANTEE_SOURCES, never input.
        row = connection.execute(
            f'SELECT {columns} FROM "{actual_table}" '
            "WHERE U_ID = ? "
            "AND LOWER(COALESCE(status, 'pending')) = 'incomplete' "
            f'ORDER BY "{source["id_column"]}" DESC LIMIT 1',
            (user_id,),
        ).fetchone()

    if row is None:
        return None

    record = {"id": row[0]}

    for column, value in zip(link_columns, row[1:]):
        record[column] = value

    return record


def resolve_grantee_record(record_key):
    """Map a dashboard record id such as "admin-3" to its owner.

    Returns {"user_id", "program", "code", "record_id"} or None when the
    id does not name an existing application row.
    """

    code, _, raw_id = str(record_key or "").rpartition("-")
    source = get_grantee_source(code)

    if source is None:
        return None

    try:
        record_id = int(raw_id)
    except ValueError:
        return None

    with database_connection() as connection:
        table_names = {
            row[0].casefold(): row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

        actual_table = table_names.get(source["table"].casefold())

        if actual_table is None:
            return None

        row = connection.execute(
            f'SELECT U_ID FROM "{actual_table}" '
            f'WHERE "{source["id_column"]}" = ?',
            (record_id,),
        ).fetchone()

    if row is None or row[0] is None:
        return None

    return {
        "user_id": int(row[0]),
        "program": source["program"],
        "code": code,
        "record_id": record_id,
    }


def log_admin_decision(
    connection,
    admin_role,
    student_sid,
    program,
    old_status,
    new_status,
    source,
):
    """Append one admin decision to the real-time decision log."""

    connection.execute(
        """
        INSERT INTO Admin_Decision_Log
            (Admin_Role, Student_SID, Program, Old_Status, New_Status, Source)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            admin_role or "admin",
            student_sid or "",
            program,
            old_status or "Pending",
            new_status,
            source,
        ),
    )


def application_file_extension(data):
    """Return the file extension for a supported upload, or an empty string."""

    known_types = (
        (b"\xff\xd8\xff", ".jpg"),            # JPEG
        (b"\x89PNG\r\n\x1a\n", ".png"),       # PNG
        (b"%PDF-", ".pdf"),                   # PDF
    )

    for signature, extension in known_types:
        if data.startswith(signature):
            return extension

    return ""


def save_application_file(data, program, document):
    """Write an uploaded document into Images/Application_Images.

    Returns the link stored in the database, for example
    /Images/Application_Images/working/id_picture-20261122-101500-ab12cd34.jpg
    """

    if not data:
        return None

    extension = application_file_extension(data)

    if not extension:
        return None

    folder = APPLICATION_IMAGE_DIR / program
    folder.mkdir(parents=True, exist_ok=True)

    filename = (
        f"{document}-{time.strftime('%Y%m%d-%H%M%S')}"
        f"-{secrets.token_hex(4)}{extension}"
    )

    (folder / filename).write_bytes(data)

    return f"{APPLICATION_IMAGE_URL}/{program}/{filename}"


def message_attachment_extension(data):
    """Return the file extension for a supported message attachment."""

    extension = application_file_extension(data)
    if extension:
        return extension

    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"

    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"

    return ""


def decode_message_attachment(encoded, original_name=""):
    """Decode a base64 private-message attachment.

    Returns (url, display_name, error_message). Empty input returns
    (None, None, None).
    """

    text = str(encoded or "").strip()
    if not text:
        return None, None, None

    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1].strip()

    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        data = b""

    if not data:
        return None, None, "The attached file could not be read."

    if len(data) > MAX_MESSAGE_ATTACHMENT_BYTES:
        return None, None, "The attached file must not exceed 10 MB."

    extension = message_attachment_extension(data)
    if not extension:
        return None, None, "Attach a JPG, PNG, WebP, GIF, or PDF file."

    folder = APPLICATION_IMAGE_DIR / "messages"
    folder.mkdir(parents=True, exist_ok=True)

    filename = (
        f"attachment-{time.strftime('%Y%m%d-%H%M%S')}"
        f"-{secrets.token_hex(4)}{extension}"
    )
    (folder / filename).write_bytes(data)

    safe_name = os.path.basename(str(original_name or "").strip())[:120]
    display_name = safe_name or f"attachment{extension}"

    return f"{APPLICATION_IMAGE_URL}/messages/{filename}", display_name, None


def decode_upload(encoded, label="certificate", required=True):
    """Decode a base64 upload. Returns (bytes, error_message).

    An empty optional upload returns (None, None).
    """

    if not required and not (encoded or "").strip():
        return None, None

    try:
        data = base64.b64decode(encoded or "", validate=True)
    except (binascii.Error, ValueError):
        data = b""

    if not data:
        return None, f"Attach the {label} (JPG, PNG, or PDF)."

    if len(data) > MAX_ID_FILE_BYTES:
        return None, f"The {label} file must not exceed 2 MB."

    if not application_file_extension(data):
        return None, f"The {label} must be a JPG, PNG, or PDF file."

    return data, None


def parse_checkbox(value):
    """Return 1 or 0 for yes/no style values, or None if unrecognised."""

    text = str(value).strip().lower()

    if text in {"1", "true", "yes", "on", "y"}:
        return 1

    if text in {"0", "false", "no", "off", "n", ""}:
        return 0

    return None


# =========================================================
# PAGE FINDER
# =========================================================

def _page_key(name):
    """Compare file names ignoring case, spaces, '&', '_' and '-'."""

    return re.sub(r"[\s&_-]+", "", name).casefold()


def find_page(folder, *filenames):
    """Find an HTML page.

    Order: exact file name in the folder, then a loose match in the
    folder, then a loose match anywhere under the HTML directory.
    """

    for name in filenames:
        candidate = folder / name

        if candidate.is_file():
            return candidate

    wanted = {_page_key(name) for name in filenames}

    for root, recursive in ((folder, False), (HTML_DIR, True)):
        if not root.is_dir():
            continue

        try:
            items = root.rglob("*") if recursive else root.iterdir()

            for item in items:
                if item.is_file() and _page_key(item.name) in wanted:
                    return item

        except OSError:
            continue

    return None


# =========================================================
# STATIC FILE PROTECTION
# =========================================================

# Anything not matched by a route is served as a static file from the
# project folder. These paths must never be served that way:
#   - the HTML folder (pages are served through protected routes)
#   - database, schema and source files
#   - hidden folders and files such as .git or .idea
HTML_URL_PREFIX = "/" + HTML_DIR.name.casefold()
BLOCKED_EXTENSIONS = (".db", ".sqlite", ".sqlite3", ".sql", ".py", ".pyc")


def is_blocked_static(route):
    """Return True if a lowercase URL path must not be served statically."""

    if route == HTML_URL_PREFIX or route.startswith(HTML_URL_PREFIX + "/"):
        return True

    if route.endswith(BLOCKED_EXTENSIONS):
        return True

    return any(part.startswith(".") for part in route.split("/") if part)


# Built-in static Administrator login.
# This remains separate from database-based ID accounts.
STATIC_ADMIN_LOGIN_ID = "QWE"
STATIC_ADMIN_PASSWORD = "qwe123"

# Session token -> database user ID.
SESSIONS = {}

# Admin session token -> role.
# Roles: "super_admin" or "admin".
ADMIN_SESSIONS = {}

# Admin session token -> "User" U_ID (the built-in admin has no row).
ADMIN_ACCOUNTS = {}

# Worker session token -> database user ID.
# Staff accounts use the Worker dashboard.
WORKER_SESSIONS = {}


def _load_sessions_from_db():
    """Load persisted sessions from the database into memory on startup."""
    global SESSIONS, ADMIN_SESSIONS, WORKER_SESSIONS, ADMIN_ACCOUNTS
    if not DATABASE_PATH.is_file():
        return
    try:
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5)
        try:
            rows = conn.execute(
                "SELECT token, session_type, value FROM Portal_Sessions"
            ).fetchall()
        finally:
            conn.close()
        for token, session_type, value in rows:
            if session_type == "user":
                try:
                    SESSIONS[token] = int(value)
                except (ValueError, TypeError):
                    pass
            elif session_type == "admin":
                # New rows store "role:U_ID"; older rows store just the role.
                role, _, account_id = str(value).partition(":")
                ADMIN_SESSIONS[token] = role

                if account_id.isdigit():
                    ADMIN_ACCOUNTS[token] = int(account_id)
            elif session_type == "worker":
                try:
                    WORKER_SESSIONS[token] = int(value)
                except (ValueError, TypeError):
                    pass
    except sqlite3.Error as err:
        print("Session restore error:", err)


def _save_session_to_db(token, session_type, value):
    """Persist a new session token to the database."""
    if not DATABASE_PATH.is_file():
        return
    try:
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO Portal_Sessions "
                "(token, session_type, value) VALUES (?, ?, ?)",
                (token, session_type, str(value)),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as err:
        print("Session save error:", err)


def _delete_session_from_db(token):
    """Remove an invalidated session token from the database."""
    if not token or not DATABASE_PATH.is_file():
        return
    try:
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5)
        try:
            conn.execute(
                "DELETE FROM Portal_Sessions WHERE token = ?",
                (token,),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as err:
        print("Session delete error:", err)


# =========================================================
# SYSTEM SETTINGS AND MAINTENANCE MODE
# =========================================================

def _get_setting(key, default=""):
    if not DATABASE_PATH.is_file():
        return default

    try:
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5)
        try:
            row = conn.execute(
                "SELECT setting_value FROM System_Settings "
                "WHERE setting_key = ?",
                (key,),
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as err:
        print("Settings read error:", err)
        return default

    if row is None or row[0] is None:
        return default

    return row[0]


def _set_setting(key, value):
    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO System_Settings (setting_key, setting_value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_at = CURRENT_TIMESTAMP
            """,
            (key, value),
        )


def maintenance_state():
    """Return the portal-wide maintenance state."""

    state = {"enabled": False, "message": "", "updated_at": ""}
    raw = _get_setting(MAINTENANCE_SETTING_KEY)

    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None

        if isinstance(data, dict):
            state["enabled"] = bool(data.get("enabled"))
            state["message"] = str(data.get("message") or "")
            state["updated_at"] = str(data.get("updated_at") or "")

    return state


def save_maintenance_state(enabled, message):
    state = {
        "enabled": bool(enabled),
        "message": message if enabled else "",
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _set_setting(MAINTENANCE_SETTING_KEY, json.dumps(state))
    return state


def log_maintenance_action(actor, action, details=""):
    try:
        with database_connection() as connection:
            connection.execute(
                "INSERT INTO Maintenance_Log (L_Time, Actor, Action, Details) "
                "VALUES (?, ?, ?, ?)",
                (
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    actor,
                    action,
                    details,
                ),
            )
    except sqlite3.Error as err:
        print("Maintenance log error:", err)


def format_size(num_bytes):
    """Human-readable byte count (2.8 MB, 512 KB, ...)."""

    size = float(max(0, num_bytes or 0))

    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024

    return f"{size:.1f} GB"


# =========================================================
# DATABASE
# =========================================================

@contextmanager
def database_connection():
    """Open and safely close a SQLite connection."""

    connection = sqlite3.connect(DATABASE_PATH, timeout=10)

    try:
        with connection:
            yield connection
    finally:
        connection.close()


def migrate_legacy_id_column(connection):
    """Rename the old U_Mail column to U_SID if it still exists."""

    tables = {
        row[0].casefold()
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }

    if "user" not in tables:
        return

    columns = {
        row[1].casefold()
        for row in connection.execute(
            'PRAGMA table_info("User")'
        ).fetchall()
    }

    if "u_mail" in columns and "u_sid" not in columns:
        connection.execute(
            'ALTER TABLE "User" RENAME COLUMN U_Mail TO U_SID'
        )
        print('Renamed column "U_Mail" to "U_SID".')


def migrate_document_links(connection):
    """Move stored document BLOBs into Images/Application_Images.

    Older databases kept each uploaded document inside the table as a
    BLOB. Every stored file is written to the workspace folder, the value
    becomes a TEXT link, and the table is rebuilt with the new column.
    """

    for table, program, ddl, column_map in DOCUMENT_LINK_MIGRATIONS:
        table_info = connection.execute(
            f'PRAGMA table_info("{table}")'
        ).fetchall()

        if not table_info:
            continue

        existing = {row[1] for row in table_info}
        old_columns = [
            (old, new)
            for old, new in column_map
            if old in existing
        ]

        if not old_columns:
            continue

        column_names = [row[1] for row in table_info]
        select_columns = ", ".join(
            f'"{name}"' for name in column_names
        )
        rows = connection.execute(
            f'SELECT {select_columns} FROM "{table}"'
        ).fetchall()

        connection.execute(
            f'ALTER TABLE "{table}" RENAME TO "{table}__legacy"'
        )
        connection.execute(ddl)

        new_columns = [
            row[1]
            for row in connection.execute(
                f'PRAGMA table_info("{table}")'
            ).fetchall()
        ]
        insert_sql = (
            f'INSERT INTO "{table}" ('
            + ", ".join(f'"{name}"' for name in new_columns)
            + ") VALUES ("
            + ", ".join("?" for _ in new_columns)
            + ")"
        )

        for row in rows:
            record = dict(zip(column_names, row))

            for old, new in old_columns:
                record[new] = save_application_file(
                    record.pop(old),
                    program,
                    old.removesuffix("_blob"),
                )

            connection.execute(
                insert_sql,
                [record.get(name) for name in new_columns],
            )

        connection.execute(f'DROP TABLE "{table}__legacy"')

        print(
            f'Migrated {table}: documents are now links under '
            f'Images/Application_Images/{program}.'
        )


def initialize_database():
    """Verify the User table and its required columns."""

    if not DATABASE_PATH.is_file() and not SCHEMA_PATH.is_file():
        raise FileNotFoundError(
            "Database and schema were not found.\n"
            f"Database: {DATABASE_PATH}\n"
            f"Schema: {SCHEMA_PATH}"
        )

    with database_connection() as connection:
        # Migrate an existing database before the schema script runs,
        # so the schema never sees the old column name.
        migrate_legacy_id_column(connection)

        if SCHEMA_PATH.is_file():
            connection.executescript(
                SCHEMA_PATH.read_text(encoding="utf-8")
            )

        # Migrate again in case the schema script just created the
        # table using the old column name.
        migrate_legacy_id_column(connection)

        # Convert old document BLOB columns to TEXT links stored in
        # Images/Application_Images (no-op once already converted).
        migrate_document_links(connection)

        # Scholarship application tables (no-op if they already exist).
        connection.execute(ADMIN_SCHOLAR_DDL)
        connection.execute(SPORTS_SCHOLAR_DDL)
        connection.execute(UNIFAST_SCHOLAR_DDL)
        connection.execute(WORKING_SCHOLAR_DDL)
        connection.execute(ACADEMIC_SCHOLAR_DDL)
        connection.execute(OTHER_RELATIVE_DDL)
        connection.execute(ANNOUNCEMENT_DDL)

        announcement_columns = {
            row[1].casefold()
            for row in connection.execute(
                'PRAGMA table_info("Announcement")'
            ).fetchall()
        }

        if "a_audience" not in announcement_columns:
            connection.execute(
                "ALTER TABLE Announcement "
                "ADD COLUMN A_Audience TEXT DEFAULT 'All'"
            )

        # The old AI audit table is replaced by the admin decision log.
        connection.execute(ADMIN_DECISION_LOG_DDL)
        connection.execute("DROP TABLE IF EXISTS AI_Audit_Log")
        # Persistent session table (survives server restarts).
        connection.execute(SESSION_TABLE_DDL)
        # Maintenance mode and its audit trail.
        connection.execute(SYSTEM_SETTINGS_DDL)
        connection.execute(MAINTENANCE_LOG_DDL)
        # Worker <-> student direct messages.
        connection.execute(PRIVATE_MESSAGE_DDL)

        pm_columns = {
            row[1].casefold()
            for row in connection.execute(
                'PRAGMA table_info("Private_Message")'
            ).fetchall()
        }

        if "pm_attachment_url" not in pm_columns:
            connection.execute(
                "ALTER TABLE Private_Message "
                "ADD COLUMN PM_Attachment_URL TEXT"
            )

        if "pm_attachment_name" not in pm_columns:
            connection.execute(
                "ALTER TABLE Private_Message "
                "ADD COLUMN PM_Attachment_Name TEXT"
            )

        if "pm_worker_read" not in pm_columns:
            connection.execute(
                "ALTER TABLE Private_Message "
                "ADD COLUMN PM_Worker_Read INTEGER DEFAULT 0"
            )
            connection.execute(
                "UPDATE Private_Message SET PM_Worker_Read = 1 "
                "WHERE LOWER(PM_Sender) = 'worker'"
            )

        tables = {
            row[0].casefold()
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            ).fetchall()
        }

        if "user" not in tables:
            raise RuntimeError('Missing database table: "User"')

        columns = {
            row[1].casefold()
            for row in connection.execute(
                'PRAGMA table_info("User")'
            ).fetchall()
        }

        required_columns = {
            "u_id",
            "u_type",
            "u_sid",
            "u_pass",
            "u_status",
        }

        missing_columns = required_columns - columns

        if missing_columns:
            raise RuntimeError(
                'The "User" table is missing columns: '
                + ", ".join(sorted(missing_columns))
                + ". Back up the database and migrate the old column names."
            )

        # Database-backed administrator accounts are Scholarship Heads.
        # The built-in system administrator is configured separately.
        connection.execute(
            'UPDATE "User" SET U_Type = ? '
            'WHERE LOWER(TRIM(U_Type)) IN (?, ?)',
            ("Head", "admin", "administrator"),
        )

        # These indexes accelerate the case-insensitive sign-in lookup and
        # are safe to create on existing databases without changing rows.
        connection.execute(
            'CREATE INDEX IF NOT EXISTS idx_user_sid_lower '
            'ON "User" (LOWER(U_SID))'
        )

        # Message history and worker threads filter by student/program and
        # display messages in ID order.
        connection.execute(
            "CREATE INDEX IF NOT EXISTS "
            "idx_private_message_student_program_id "
            "ON Private_Message (PM_Student_ID, PM_Program, PM_ID)"
        )

    print("Database initialized.")
    print("Database path:", DATABASE_PATH)
    print('Verified "User" table with U_SID and U_Type.')
    # Reload any sessions that were persisted before this restart.
    _load_sessions_from_db()
    print("Sessions restored from database.")


# =========================================================
# SCHOOL ID VALIDATION
# =========================================================

# 3-32 characters: letters, numbers, and hyphens.
# Change this pattern if your school IDs follow a fixed format.
SCHOOL_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}")
SCHOOL_ID_ERROR = "Enter a valid ID (3-32 letters, numbers, or hyphens)."
WORKER_ID_PATTERN = re.compile(r"SCC-W-\d{8}", re.IGNORECASE)
WORKER_ID_ERROR = "Enter a Worker ID from the dummy Workers data (for example, SCC-W-00015031)."


def normalize_school_id(value):
    """Trim and uppercase an ID for consistent storage."""

    return (value or "").strip().upper()


def is_valid_school_id(value):
    """Validate the format of a school or worker ID."""

    return bool(SCHOOL_ID_PATTERN.fullmatch(value or ""))


def is_dummy_worker_id(value):
    """Check the Worker ID format and require a matching dummy profile."""

    school_id = normalize_school_id(value)
    return bool(
        WORKER_ID_PATTERN.fullmatch(school_id)
        and school_id in load_worker_lookup()
    )


# =========================================================
# PASSWORD HELPERS
# =========================================================

def hash_password(password):
    """Hash a password using PBKDF2-HMAC-SHA256."""

    salt = secrets.token_bytes(16)

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )

    return (
        f"pbkdf2_sha256${PASSWORD_HASH_ITERATIONS}"
        f"${salt.hex()}${digest.hex()}"
    )


def verify_password(password, stored_hash):
    """Verify a password against its stored hash."""

    try:
        algorithm, iterations_text, salt_text, expected = (
            stored_hash.split("$")
        )

        if algorithm != "pbkdf2_sha256":
            return False

        iterations = int(iterations_text)
        salt = bytes.fromhex(salt_text)

        if iterations < 1 or len(salt) != 16:
            return False

        if len(expected) != 64:
            return False

    except (ValueError, TypeError, AttributeError):
        return False

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    ).hex()

    return hmac.compare_digest(digest, expected)


# =========================================================
# PASSWORD RESET (DATE OF BIRTH)
# =========================================================

RESET_MAX_ATTEMPTS = 5
RESET_LOCK_SECONDS = 15 * 60

# Normalized school ID -> failed date-of-birth attempts (in-memory).
RESET_FAILURES = {}
RESET_FAILURE_LOCK = threading.Lock()


def reset_lock_remaining(key):
    """Seconds left before a locked school ID may try again, or 0."""

    with RESET_FAILURE_LOCK:
        entry = RESET_FAILURES.get(key)

        if entry is None:
            return 0

        locked_until = entry["locked_until"]

        if locked_until <= 0:
            return 0

        remaining = locked_until - time.time()

        if remaining <= 0:
            RESET_FAILURES.pop(key, None)
            return 0

        return math.ceil(remaining)


def register_reset_failure(key):
    """Count a failed attempt; return attempts left, or None when locked."""

    with RESET_FAILURE_LOCK:
        entry = RESET_FAILURES.setdefault(
            key,
            {"count": 0, "locked_until": 0.0},
        )
        entry["count"] += 1

        if entry["count"] >= RESET_MAX_ATTEMPTS:
            entry["locked_until"] = time.time() + RESET_LOCK_SECONDS
            entry["count"] = 0
            return None

        return RESET_MAX_ATTEMPTS - entry["count"]


def clear_reset_failures(key):
    with RESET_FAILURE_LOCK:
        RESET_FAILURES.pop(key, None)


# =========================================================
# HTTP HANDLER
# =========================================================

class PortalHandler(SimpleHTTPRequestHandler):

    def __init__(self, *args, **kwargs):
        super().__init__(
            *args,
            directory=str(PROJECT_ROOT),
            **kwargs,
        )

    def end_headers(self):
        # Static files (CSS, images, ...) must be re-checked by the browser
        # on every load, so edited files such as Images/Background.jpg show
        # up right away. Unchanged files still return a fast "304 Not Modified".
        if getattr(self, "_serve_static", False):
            self.send_header("Cache-Control", "no-cache")

        super().end_headers()

    # -----------------------------------------------------
    # GET ROUTES
    # -----------------------------------------------------

    def do_GET(self):
        requested_path = urlsplit(self.path).path

        for _ in range(5):
            decoded_path = unquote(requested_path)

            if decoded_path == requested_path:
                break

            requested_path = decoded_path

        requested_path = posixpath.normpath(requested_path)
        route = requested_path.casefold()

        if route == "/api/maintenance-status":
            state = maintenance_state()
            self._send_json(
                {
                    "maintenance": {
                        "enabled": state["enabled"],
                        "message": state["message"]
                        or DEFAULT_MAINTENANCE_MESSAGE,
                    }
                }
            )
            return

        # Student and staff pages pause while maintenance mode is on.
        if route.startswith(MAINTENANCE_BLOCKED_GET_PREFIXES):
            if maintenance_state()["enabled"]:
                self._serve_maintenance_page()
                return

        if route in {"/", "/index.html", "/login"}:
            self._serve_html_file(LOGIN_DIR, "index.html")
            return

        if route in {"/register", "/register.html"}:
            self._serve_html_file(LOGIN_DIR, "register.html")
            return

        if route in {"/admin", "/admin.html"}:
            self._show_admin()
            return

        if route in {"/worker", "/worker.html"}:
            self._show_worker()
            return

        if route in {"/super-admin", "/super_admin", "/super_admin.html"}:
            self._show_super_admin()
            return

        if route in {"/landuser", "/landuser.html", "/dashboard"}:
            self._show_landuser()
            return

        # ----- Sidebar pages -----

        if route in {"/profile", "/profile.html"}:
            self._show_profile()
            return

        if route == "/api/profile":
            self._get_profile()
            return

        if route == "/contact-us":
            self._show_contact()
            return

        # ----- Admin Scholar -----

        if route in {
            "/scholarships/admin-scholar",
            "/scholarships/admin-scholar.html",
            "/scholarships/admin_scholar.html",
        }:
            self._show_admin_scholar()
            return

        if route == "/api/scholarships/admin-scholar/me":
            self._get_my_admin_scholar()
            return

        # ----- Other Relatives -----

        if route in {
            "/scholarships/other-relatives",
            "/scholarships/other-relatives.html",
            "/scholarships/other_relatives.html",
        }:
            self._show_other_relatives()
            return

        if route == "/api/scholarships/other-relatives/me":
            self._get_my_other_relatives()
            return

        # ----- Sports and Athletics -----

        if route in {
            "/scholarships/sports-athletics",
            "/scholarships/sports-athletics.html",
            "/scholarships/sports&athletics",
            "/scholarships/sports&athletics.html",
            "/scholarships/sports_athletics.html",
            "/scholarships/sport&ath_scholar.html",
        }:
            self._show_sports_scholar()
            return

        if route == "/api/scholarships/sports-athletics/me":
            self._get_my_sports_scholar()
            return

        # ----- UniFAST -----

        if route in {
            "/scholarships/unifast",
            "/scholarships/unifast.html",
            "/scholarships/unifast-scholar",
            "/scholarships/unifast_scholar.html",
        }:
            self._show_unifast_scholar()
            return

        if route == "/api/scholarships/unifast/me":
            self._get_my_unifast_scholar()
            return

        # ----- Working Scholar -----

        if route in {
            "/scholarships/working-scholar",
            "/scholarships/working-scholar.html",
            "/scholarships/working_scholar.html",
        }:
            self._show_working_scholar()
            return

        if route == "/api/scholarships/working-scholar/me":
            self._get_my_working_scholar()
            return

        # ----- Academic Scholarship -----

        if route in {
            "/scholarships/academic-scholarship",
            "/scholarships/academic-scholarship.html",
            "/scholarships/academic-scholar",
            "/scholarships/academic_scholarship.html",
            "/scholarships/academic_scholar.html",
        }:
            self._show_academic_scholar()
            return

        if route == "/api/scholarships/academic-scholar/me":
            self._get_my_academic_scholar()
            return

        # ----- Admin / staff APIs -----

        if route == "/api/admin-data":
            self._get_admin_data()
            return

        # ----- System monitoring (Administrator only) -----

        if route == "/api/system/overview":
            self._system_overview()
            return

        if route == "/api/system/tables":
            self._system_tables()
            return

        if route == "/api/system/table-data":
            self._system_table_data()
            return

        if route == "/api/system/maintenance-log":
            self._system_maintenance_log()
            return

        if route == "/api/staff":
            self._get_staff()
            return

        if route == "/api/grantees":
            self._get_grantees()
            return

        if route == "/api/announcements":
            self._get_announcements()
            return

        if route == "/api/messages":
            self._get_messages()
            return

        if route == "/logout":
            self._logout()
            return

        if route == "/admin-logout":
            self._admin_logout()
            return

        if route == "/favicon.ico":
            # Browsers request this automatically. Serve the real icon if
            # one exists in the project folder, otherwise answer "no content".
            icon_path = PROJECT_ROOT / "favicon.ico"

            if not icon_path.is_file():
                self.send_response(204)
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                return

            self._serve_static = True
            super().do_GET()
            return

        if is_blocked_static(route):
            self.send_error(404, "Page not found")
            return

        # Everything else is a static file served from the project folder.
        self._serve_static = True
        super().do_GET()

    # -----------------------------------------------------
    # POST ROUTES
    # -----------------------------------------------------

    def do_POST(self):
        route = urlsplit(self.path).path.casefold()

        allowed_routes = {
            "/login",
            "/register",
            "/logout",
            "/admin-logout",
            "/worker-logout",
            "/api/add-admin",
            "/api/staff/add",
            "/api/staff",
            "/api/scholarships/admin-scholar",
            "/api/scholarships/other-relatives",
            "/api/scholarships/sports-athletics",
            "/api/scholarships/unifast",
            "/api/scholarships/working-scholar",
            "/api/scholarships/academic-scholar",
            "/api/grantees/update-status",
            "/api/grantees/approve-excel",
            "/api/grantees/export",
            "/api/announcements",
            "/api/messages",
            "/api/ai/chat",
            "/api/profile/password",
            "/api/password-reset/verify",
            "/api/system/maintenance",
            "/api/system/run-action",
        }

        if route not in allowed_routes:
            self.send_error(404, "Page not found")
            return

        # Student and staff operations pause during maintenance mode.
        if route in MAINTENANCE_BLOCKED_POST_ROUTES:
            if maintenance_state()["enabled"]:
                self._send_json(
                    {
                        "error": (
                            "The portal is under maintenance. "
                            "Please try again later."
                        )
                    },
                    503,
                )
                return

        if route == "/logout":
            self._logout()
            return

        if route == "/worker-logout":
            self._worker_logout()
            return

        if route == "/admin-logout":
            self._admin_logout()
            return

        if route == "/api/ai/chat":
            self._ai_chat()
            return

        if route == "/api/grantees/approve-excel":
            self._approve_grantees_from_excel()
            return

        if route == "/api/scholarships/working-scholar":
            form = self._read_form(MAX_WORKING_FORM_BYTES)
        elif route == "/api/scholarships/unifast":
            form = self._read_form(MAX_UNIFAST_FORM_BYTES)
        elif route == "/api/scholarships/academic-scholar":
            form = self._read_form(MAX_ACADEMIC_FORM_BYTES)
        elif route in {
            "/api/scholarships/admin-scholar",
            "/api/scholarships/other-relatives",
            "/api/scholarships/sports-athletics",
        }:
            form = self._read_form(MAX_UPLOAD_FORM_BYTES)
        elif route == "/api/messages":
            form = self._read_form(MAX_MESSAGE_FORM_BYTES)
        else:
            form = self._read_form()

        if form is None:
            return

        if route == "/api/scholarships/admin-scholar":
            self._submit_admin_scholar(form)

        elif route == "/api/scholarships/other-relatives":
            self._submit_other_relatives(form)

        elif route == "/api/scholarships/sports-athletics":
            self._submit_sports_scholar(form)

        elif route == "/api/scholarships/unifast":
            self._submit_unifast_scholar(form)

        elif route == "/api/scholarships/working-scholar":
            self._submit_working_scholar(form)

        elif route == "/api/scholarships/academic-scholar":
            self._submit_academic_scholar(form)

        elif route == "/api/grantees/update-status":
            self._update_grantee_status(form)

        elif route == "/api/grantees/export":
            self._export_grantees_excel(form)

        elif route == "/api/announcements":
            self._post_announcement(form)

        elif route == "/api/messages":
            self._post_message(form)

        elif route == "/login":
            self._login(form)

        elif route == "/register":
            self._register(form)

        elif route == "/api/add-admin":
            self._add_admin(form)

        elif route in {"/api/staff/add", "/api/staff"}:
            self._add_staff(form)

        elif route == "/api/profile/password":
            self._post_profile_password(form)

        elif route == "/api/password-reset/verify":
            self._reset_password_with_dob(form)

        elif route == "/api/system/maintenance":
            self._post_system_maintenance(form)

        elif route == "/api/system/run-action":
            self._post_system_action(form)

    # -----------------------------------------------------
    # FORM HELPERS
    # -----------------------------------------------------

    def _read_form(self, max_bytes=MAX_FORM_BYTES):
        """Read JSON or URL-encoded form data."""

        content_type = self.headers.get_content_type()

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400, "Invalid form length")
            return None

        if length <= 0 or length > max_bytes:
            if content_type == "application/json":
                self._send_json(
                    {"error": "Request body is empty or exceeds the maximum allowed size."},
                    400,
                )
            else:
                self.send_error(400, "Invalid form length")
            return None

        try:
            body = self.rfile.read(length).decode("utf-8")

            if content_type == "application/json":
                data = json.loads(body)

                if not isinstance(data, dict):
                    self.send_error(400, "Expected a JSON object")
                    return None

                # Keep compatibility with the existing _field() method.
                return {
                    key: [str(value) if value is not None else ""]
                    for key, value in data.items()
                }

            elif content_type == "application/x-www-form-urlencoded":
                return parse_qs(
                    body,
                    keep_blank_values=True,
                    max_num_fields=100,
                )

            else:
                self.send_error(
                    415,
                    "Expected JSON or URL-encoded form data",
                )
                return None

        except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
            self.send_error(400, "Invalid form data")
            return None

    @staticmethod
    def _field(form, name):
        values = form.get(name, [])
        return values[0] if values else ""

    # -----------------------------------------------------
    # COOKIE AND SESSION HELPERS
    # -----------------------------------------------------

    def _cookie_value(self, name):
        cookie = SimpleCookie()

        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None

        morsel = cookie.get(name)
        return morsel.value if morsel else None

    def _admin_role(self):
        token = self._cookie_value("portal_admin")
        return ADMIN_SESSIONS.get(token or "")

    def _is_authenticated_admin(self):
        role = self._admin_role()

        if role == "super_admin":
            return True

        if role != "admin":
            return False

        token = self._cookie_value("portal_admin") or ""
        user_id = ADMIN_ACCOUNTS.get(token)

        if user_id is None:
            return False

        try:
            with database_connection() as connection:
                account = connection.execute(
                    'SELECT U_Type FROM "User" WHERE U_ID = ?',
                    (user_id,),
                ).fetchone()
        except sqlite3.Error as error:
            print("Admin session account lookup error:", error)
            return False

        if account and str(account[0] or "").strip().casefold() in {
            "head",
            "admin",
            "administrator",
        }:
            return True

        ADMIN_SESSIONS.pop(token, None)
        ADMIN_ACCOUNTS.pop(token, None)
        _delete_session_from_db(token)
        return False

    def _is_super_admin(self):
        return self._admin_role() == "super_admin"

    # -----------------------------------------------------
    # RESPONSE HELPERS
    # -----------------------------------------------------

    def _redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _send_html(self, page, status=200):
        content = page.encode("utf-8")

        self.send_response(status)
        self.send_header(
            "Content-Type",
            "text/html; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        self.wfile.write(content)

    def _send_json(self, data, status=200, headers=None):
        content = json.dumps(data).encode("utf-8")

        self.send_response(status)
        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")

        for name, value in headers or ():
            self.send_header(name, value)

        self.end_headers()

        self.wfile.write(content)

    # -----------------------------------------------------
    # SERVE HTML
    # -----------------------------------------------------

    def _serve_html_file(self, folder, *filenames):
        """Serve the first matching HTML file (tolerant file lookup)."""

        page_path = find_page(folder, *filenames)

        if page_path is None:
            print("HTML file not found. Looked for", filenames, "in", folder)
            self.send_error(404, f"Page not found: {folder / filenames[0]}")
            return

        page = page_path.read_text(encoding="utf-8")
        self._send_html(page)

    def _show_contact(self):
        """Show the scholarship office's contact details."""

        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._send_html(
            "<!DOCTYPE html><html lang='en'><head>"
            "<meta charset='UTF-8'>"
            "<meta name='viewport' content='width=device-width, "
            "initial-scale=1.0'>"
            "<title>Contact Us | St. Cecilia's College</title>"
            "<style>"
            "body{margin:0;min-height:100vh;background:#f7f7f7;"
            "color:#202521;font-family:'Segoe UI',Arial,sans-serif;"
            "padding:32px 18px;}"
            ".sheet{max-width:760px;margin:0 auto;}"
            ".eyebrow{margin:0 0 6px;color:#922b21;font-size:11px;"
            "font-weight:800;letter-spacing:.16em;text-transform:uppercase;}"
            "h1{margin:0 0 10px;font-family:Georgia,'Times New Roman',serif;"
            "font-size:34px;font-weight:400;}"
            ".lead{margin:0 0 24px;color:#6a6f6b;font-size:14px;"
            "line-height:1.65;}"
            ".cards{display:grid;grid-template-columns:"
            "repeat(auto-fit,minmax(260px,1fr));gap:18px;}"
            ".card{padding:24px 22px;background:#fff;"
            "border:1px solid #e6dcda;border-top:4px solid #922b21;"
            "border-radius:12px;box-shadow:0 4px 14px rgba(0,0,0,.05);}"
            ".icon{display:flex;align-items:center;justify-content:center;"
            "width:46px;height:46px;margin-bottom:14px;border-radius:50%;"
            "background:#f5e9e7;color:#922b21;font-size:21px;}"
            "h2{margin:0 0 8px;font-family:Georgia,'Times New Roman',serif;"
            "font-size:22px;font-weight:400;}"
            ".card p{margin:0 0 14px;color:#6a6f6b;font-size:12px;"
            "line-height:1.6;}"
            ".cards a{color:#922b21;font-size:16px;font-weight:700;"
            "text-decoration:none;overflow-wrap:anywhere;}"
            ".cards a:hover{text-decoration:underline;}"
            ".back{display:inline-block;margin-top:26px;color:#922b21;"
            "font-size:13px;font-weight:700;text-decoration:none;}"
            ".back:hover{text-decoration:underline;}"
            "</style></head><body><main class='sheet'>"
            "<p class='eyebrow'>St. Cecilia's College</p>"
            "<h1>Contact Us</h1>"
            "<p class='lead'>Reach the scholarship office for questions "
            "about your application, requirements, or portal account.</p>"
            "<div class='cards'>"
            "<section class='card'>"
            "<div class='icon' aria-hidden='true'>&#9742;</div>"
            "<h2>Call the Scholarship Office</h2>"
            "<p>Available Monday to Friday, 8:00 AM to 5:00 PM.</p>"
            "<a href='tel:+639123456789'>0912 345 6789</a>"
            "</section>"
            "<section class='card'>"
            "<div class='icon' aria-hidden='true'>&#9993;</div>"
            "<h2>Email the Scholarship Office</h2>"
            "<p>Send your questions and we will get back to you within "
            "two working days.</p>"
            "<a href='mailto:scc.scholarship@example.com'>"
            "scc.scholarship@example.com</a>"
            "</section>"
            "</div>"
            "<a class='back' href='/landuser'>Back to your dashboard</a>"
            "</main></body></html>"
        )

    def _serve_maintenance_page(self):
        """Explain that the student and staff areas are paused."""

        state = maintenance_state()
        message = html.escape(
            state["message"] or DEFAULT_MAINTENANCE_MESSAGE
        )

        self._send_html(
            "<!DOCTYPE html><html lang='en'><head>"
            "<meta charset='UTF-8'>"
            "<meta name='viewport' content='width=device-width, "
            "initial-scale=1.0'>"
            "<title>Under Maintenance | St. Cecilia's College</title>"
            "<style>"
            "body{margin:0;min-height:100vh;display:flex;"
            "align-items:center;justify-content:center;"
            "background:#f7f9fd;color:#173b65;"
            "font-family:'Segoe UI',Arial,sans-serif;padding:24px;}"
            ".card{max-width:520px;width:100%;padding:42px 36px;"
            "background:#fff;border:1px solid #dce6f4;"
            "border-radius:16px;text-align:center;"
            "box-shadow:0 18px 50px rgba(23,63,112,.10);}"
            ".icon{display:flex;align-items:center;justify-content:center;"
            "width:72px;height:72px;margin:0 auto 20px;"
            "border-radius:50%;background:#eaf2ff;color:#2463b8;"
            "font-size:34px;}"
            "h1{margin:0 0 12px;font-size:26px;}"
            "p{margin:0;color:#71839d;font-size:14px;line-height:1.7;}"
            ".badge{display:inline-block;margin-bottom:16px;padding:6px 14px;"
            "border-radius:999px;background:#fff3d9;color:#9a6200;"
            "font-size:11px;font-weight:800;letter-spacing:.08em;"
            "text-transform:uppercase;}"
            "a{display:inline-block;margin-top:24px;color:#2463b8;"
            "font-size:13px;font-weight:700;text-decoration:none;}"
            "a:hover{text-decoration:underline;}"
            "</style></head><body><div class='card'>"
            "<div class='icon' aria-hidden='true'>&#9881;</div>"
            "<span class='badge'>Under Maintenance</span>"
            "<h1>We&rsquo;ll be right back</h1>"
            f"<p>{message}</p>"
            "<a href='/'>Return to the sign-in page</a>"
            "</div></body></html>",
            status=503,
        )

    # -----------------------------------------------------
    # PROFILE PAGE AND API
    # -----------------------------------------------------

    def _show_profile(self):
        """Send profile links to the account's dashboard profile view."""

        identity = self._profile_identity()

        if identity is None:
            self._redirect("/")
            return

        destinations = {
            "user": "/landuser#profile",
            "worker": "/worker#profile",
            "admin": "/admin#profile",
            "super_admin": "/super-admin#profile",
        }

        self._redirect(
            destinations.get(identity["account_type"], "/")
        )

    @staticmethod
    def _format_contact(value):
        if value is None:
            return ""

        text = str(value).strip()

        if text.endswith(".0"):
            text = text[:-2]

        if text.isdigit() and len(text) == 10:
            text = "0" + text

        return text

    def _dummy_student(self, school_id):
        """Return the registrar record (name, Gmail, contact, ...) for a school ID."""

        if not school_id or not DUMMY_ACC_PATH.is_file():
            return None

        try:
            connection = sqlite3.connect(str(DUMMY_ACC_PATH), timeout=5)
            try:
                connection.row_factory = sqlite3.Row
                row = connection.execute(
                    """
                    SELECT L_name, F_name, M_name, Sex, Date_of_Birth,
                           Address, Contact, Gmail
                    FROM Students
                    WHERE UPPER(TRIM(Student_School_ID)) = UPPER(TRIM(?))
                    ORDER BY Student_ID
                    LIMIT 1
                    """,
                    (school_id,),
                ).fetchone()
            finally:
                connection.close()

        except sqlite3.Error as error:
            print("Student profile lookup error:", error)
            return None

        return dict(row) if row is not None else None

    def _dummy_worker(self, worker_id):
        """Return a local dummy Worker record for a Head or Staff ID."""

        if not worker_id:
            return None

        return load_worker_lookup().get(str(worker_id).strip().upper())

    def _account_row(self, user_id):
        """Return (school ID, status) for a "User" row."""

        try:
            with database_connection() as connection:
                return connection.execute(
                    """
                    SELECT U_SID, U_Status
                    FROM "User"
                    WHERE U_ID = ?
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Profile account lookup error:", error)
            return None

    def _profile_identity(self):
        """Describe the signed-in account (any role), or None when signed out."""

        user_id = self._authenticated_user_id()

        if user_id is not None:
            row = self._account_row(user_id)

            if row is None:
                return None

            return {
                "role": "Student",
                "account_type": "user",
                "user_id": user_id,
                "school_id": row[0] or "",
                "status": row[1] or "Active",
                "can_change_password": True,
                "notice": "",
            }

        role = self._admin_role()

        if role in {"admin", "super_admin"}:
            token = self._cookie_value("portal_admin")
            account_id = ADMIN_ACCOUNTS.get(token or "")

            if role == "super_admin":
                # Built-in static Administrator account (no database row).
                return {
                    "role": "Administrator",
                    "account_type": "super_admin",
                    "user_id": None,
                    "school_id": STATIC_ADMIN_LOGIN_ID,
                    "status": "Active",
                    "can_change_password": False,
                    "notice": (
                        "The built-in administrator password is set in the "
                        "server configuration and cannot be changed from "
                        "the portal."
                    ),
                }

            if account_id is None:
                return {
                    "role": "Scholarship Head",
                    "account_type": "admin",
                    "user_id": None,
                    "school_id": "",
                    "status": "Active",
                    "can_change_password": False,
                    "notice": (
                        "Your session started before the account update. "
                        "Log out and sign in again to load your details."
                    ),
                }

            # Scholarship Head: the database admin account.
            row = self._account_row(account_id)

            if row is None:
                return None

            return {
                "role": "Scholarship Head",
                "account_type": "admin",
                "user_id": account_id,
                "school_id": row[0] or "",
                "status": row[1] or "Active",
                "can_change_password": True,
                "notice": "",
            }

        if self._is_authenticated_worker():
            worker_id = WORKER_SESSIONS.get(
                self._cookie_value("portal_worker") or ""
            )
            row = self._account_row(worker_id)

            if row is None:
                return None

            return {
                "role": "Worker",
                "account_type": "worker",
                "user_id": worker_id,
                "school_id": row[0] or "",
                "status": row[1] or "Active",
                "can_change_password": True,
                "notice": "",
            }

        return None

    def _get_profile(self):
        identity = self._profile_identity()

        if identity is None:
            self._send_json(
                {"error": "Please sign in to view your profile."},
                401,
            )
            return

        if identity["account_type"] in {"admin", "worker"}:
            profile_data = self._dummy_worker(identity["school_id"]) or {}
        else:
            profile_data = self._dummy_student(identity["school_id"]) or {}

        first_name = (profile_data.get("F_name") or "").strip()
        middle_name = (profile_data.get("M_name") or "").strip()
        last_name = (profile_data.get("L_name") or "").strip()
        full_name = " ".join(
            part for part in (first_name, middle_name, last_name) if part
        )
        gmail = (profile_data.get("Gmail") or "").strip()

        self._send_json(
            {
                "role": identity["role"],
                "accountType": identity["account_type"],
                "schoolId": identity["school_id"],
                "status": identity["status"],
                "firstName": first_name,
                "middleName": middle_name,
                "lastName": last_name,
                "fullName": full_name,
                "sex": (profile_data.get("Sex") or "").strip(),
                "dateOfBirth": (profile_data.get("Date_of_Birth") or "").strip(),
                "address": (profile_data.get("Address") or "").strip(),
                "contact": self._format_contact(profile_data.get("Contact")),
                "gmail": gmail,
                "canChangePassword": identity["can_change_password"],
                "passwordNotice": identity["notice"],
            }
        )

    def _post_profile_password(self, form):
        identity = self._profile_identity()

        if identity is None:
            self._send_json(
                {"error": "Please sign in to change your password."},
                401,
            )
            return

        user_id = identity["user_id"]

        if not identity["can_change_password"] or user_id is None:
            self._send_json(
                {
                    "error": identity["notice"]
                    or "This account's password cannot be changed from the portal."
                },
                403,
            )
            return

        old_password = self._field(form, "old_password")
        new_password = self._field(form, "new_password")
        confirmation = self._field(form, "confirm_password")

        if (
            not new_password
            or len(new_password) > 256
            or new_password != confirmation
        ):
            self._send_json(
                {"error": "Enter a new password and make sure both entries match."},
                400,
            )
            return

        if not old_password:
            self._send_json(
                {"error": "Enter your current password."},
                400,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    'SELECT U_Pass FROM "User" WHERE U_ID = ?',
                    (user_id,),
                ).fetchone()
        except sqlite3.Error as error:
            print("Password lookup error:", error)
            self._send_json(
                {"error": "Could not verify your current password."},
                500,
            )
            return

        if row is None or not verify_password(old_password, row[0]):
            self._send_json(
                {"error": "Your current password is incorrect."},
                400,
            )
            return

        try:
            with database_connection() as connection:
                connection.execute(
                    'UPDATE "User" SET U_Pass = ? WHERE U_ID = ?',
                    (hash_password(new_password), user_id),
                )
        except sqlite3.Error as error:
            print("Password update error:", error)
            self._send_json(
                {"error": "Could not save the new password. Check the server log."},
                500,
            )
            return

        self._send_json(
            {"success": True, "message": "Password updated successfully."}
        )

    def _find_student_account(self, school_id):
        """Return (U_ID, registrar record) for an active student, or None."""

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT U_ID, U_Type, U_Status
                    FROM "User"
                    WHERE LOWER(U_SID) = LOWER(?)
                    LIMIT 1
                    """,
                    (school_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Password reset lookup error:", error)
            return None

        if row is None:
            return None

        if str(row[1] or "").strip().casefold() != "user":
            return None

        if str(row[2] or "").strip().casefold() != "active":
            return None

        record = self._dummy_student(school_id) or {}

        if not (record.get("Date_of_Birth") or "").strip():
            return None

        return row[0], record

    def _reset_password_with_dob(self, form):
        """Verify the student's date of birth, then sign them in."""

        school_id = normalize_school_id(self._field(form, "school_id"))
        dob_text = self._field(form, "date_of_birth").strip()

        if not is_valid_school_id(school_id) or not dob_text:
            self._send_json(
                {"error": "Enter your school ID and your date of birth."},
                400,
            )
            return

        try:
            submitted_dob = date.fromisoformat(dob_text)
        except ValueError:
            self._send_json({"error": "Enter a valid date of birth."}, 400)
            return

        key = school_id.casefold()
        wait = reset_lock_remaining(key)

        if wait:
            minutes = math.ceil(wait / 60)
            self._send_json(
                {
                    "error": (
                        "Too many incorrect attempts. Try again in "
                        f"{minutes} minute{'s' if minutes != 1 else ''}."
                    ),
                    "retryAfter": wait,
                },
                429,
            )
            return

        account = self._find_student_account(school_id)
        record_dob = ""

        if account is not None:
            record_dob = (account[1].get("Date_of_Birth") or "").strip()

        try:
            stored_dob = date.fromisoformat(record_dob)
        except ValueError:
            stored_dob = None

        if account is None or stored_dob != submitted_dob:
            remaining = register_reset_failure(key)

            if remaining is None:
                minutes = RESET_LOCK_SECONDS // 60
                message = (
                    "Too many incorrect attempts. Try again in "
                    f"{minutes} minutes."
                )
            else:
                message = (
                    "The school ID and date of birth do not match an "
                    "active account. "
                    f"{remaining} attempt{'s' if remaining != 1 else ''} left."
                )

            self._send_json({"error": message}, 400)
            return

        clear_reset_failures(key)
        new_password = self._field(form, "new_password")
        confirmation = self._field(form, "confirm_password")

        if not new_password:
            self._send_json(
                {
                    "success": True,
                    "message": "Date of birth verified. Choose a new password.",
                }
            )
            return

        if len(new_password) > 256 or new_password != confirmation:
            self._send_json(
                {"error": "Enter a new password and make sure both entries match."},
                400,
            )
            return

        try:
            with database_connection() as connection:
                connection.execute(
                    'UPDATE "User" SET U_Pass = ? WHERE U_ID = ?',
                    (hash_password(new_password), account[0]),
                )
        except sqlite3.Error as error:
            print("Password reset update error:", error)
            self._send_json(
                {"error": "Could not save the new password. Check the server log."},
                500,
            )
            return

        token = self._issue_user_session(account[0])

        self._send_json(
            {
                "success": True,
                "message": "Password updated. Opening your dashboard...",
                "redirect": "/landuser",
            },
            200,
            headers=[
                (
                    "Set-Cookie",
                    f"portal_session={token}; Path=/; HttpOnly; SameSite=Lax",
                ),
                (
                    "Set-Cookie",
                    "portal_worker=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
                ),
                (
                    "Set-Cookie",
                    "portal_admin=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
                ),
            ],
        )

    # -----------------------------------------------------
    # LOGIN
    # -----------------------------------------------------

    def _login(self, form):
        # Accept the school ID (or the older username field).
        login_id = normalize_school_id(
            self._field(form, "school_id")
            or self._field(form, "username")
        )

        password = self._field(form, "password")

        if not login_id or not password:
            self._redirect("/?error=invalid")
            return

        if len(login_id) > 32 or len(password) > 256:
            self._redirect("/?error=invalid")
            return

        # 1. Check the static Administrator credentials.
        # Values are encoded so non-ASCII input cannot raise an error.
        if (
            hmac.compare_digest(
                login_id.encode("utf-8"),
                STATIC_ADMIN_LOGIN_ID.encode("utf-8"),
            )
            and hmac.compare_digest(
                password.encode("utf-8"),
                STATIC_ADMIN_PASSWORD.encode("utf-8"),
            )
        ):
            self._create_admin_session("super_admin")
            return

        # 2. Find the account in the database.
        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT U_ID, U_Pass, U_Type, U_Status
                    FROM "User"
                    WHERE LOWER(U_SID) = LOWER(?)
                    LIMIT 1
                    """,
                    (login_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Login database error:", error)
            self._redirect("/?error=invalid")
            return

        if row is None:
            self._redirect("/?error=invalid")
            return

        user_id, stored_password, user_type, user_status = row

        # 3. Reject inactive accounts.
        if str(user_status or "").strip().casefold() != "active":
            self._redirect("/?error=invalid")
            return

        # 4. Verify the password.
        if not verify_password(password, stored_password):
            self._redirect("/?error=invalid")
            return

        # The built-in Administrator login is handled above. While
        # maintenance is enabled, reject every database account, including
        # Scholarship Head accounts.
        if maintenance_state()["enabled"]:
            self._redirect("/?maintenance=1")
            return

        account_type = str(user_type or "").strip().casefold()

        # 5. Admin database accounts open the Scholarship Head dashboard.
        if account_type in {"head", "admin", "administrator"}:
            self._create_admin_session("admin", user_id)
            return

        # 6. Staff accounts open the Worker dashboard.
        if account_type in {"staff", "worker"}:
            self._create_worker_session(user_id)
            return

        # 7. Regular User accounts open the User dashboard.
        if account_type == "user":
            self._create_user_session(user_id)
            return

        # Reject unknown account types.
        self._redirect("/?error=invalid")

    # -----------------------------------------------------
    # CREATE ADMIN SESSION
    # -----------------------------------------------------

    def _create_admin_session(self, role, user_id=None):
        if role not in {"super_admin", "admin"}:
            self._redirect("/")
            return

        old_admin_token = self._cookie_value("portal_admin")

        if old_admin_token:
            ADMIN_SESSIONS.pop(old_admin_token, None)
            ADMIN_ACCOUNTS.pop(old_admin_token, None)
            _delete_session_from_db(old_admin_token)

        old_student_token = self._cookie_value("portal_session")

        if old_student_token:
            SESSIONS.pop(old_student_token, None)
            _delete_session_from_db(old_student_token)

        token = secrets.token_urlsafe(32)
        ADMIN_SESSIONS[token] = role

        stored_value = role

        if user_id is not None:
            ADMIN_ACCOUNTS[token] = user_id
            stored_value = f"{role}:{user_id}"

        _save_session_to_db(token, "admin", stored_value)

        destination = "/super-admin" if role == "super_admin" else "/admin"

        self.send_response(303)
        self.send_header("Location", destination)
        self.send_header(
            "Set-Cookie",
            f"portal_admin={token}; Path=/; HttpOnly; SameSite=Lax",
        )
        self.send_header(
            "Set-Cookie",
            "portal_session=; Path=/; HttpOnly; "
            "SameSite=Lax; Max-Age=0",
        )
        self.end_headers()

    # -----------------------------------------------------
    # CREATE WORKER SESSION
    # -----------------------------------------------------

    def _create_worker_session(self, user_id):
        # Remove the previous worker session.
        old_worker_token = self._cookie_value("portal_worker")
        if old_worker_token:
            WORKER_SESSIONS.pop(old_worker_token, None)
            _delete_session_from_db(old_worker_token)

        # Remove any previous user session.
        old_user_token = self._cookie_value("portal_session")
        if old_user_token:
            SESSIONS.pop(old_user_token, None)
            _delete_session_from_db(old_user_token)

        # Remove any previous admin session.
        old_admin_token = self._cookie_value("portal_admin")
        if old_admin_token:
            ADMIN_SESSIONS.pop(old_admin_token, None)
            ADMIN_ACCOUNTS.pop(old_admin_token, None)
            _delete_session_from_db(old_admin_token)

        token = secrets.token_urlsafe(32)
        WORKER_SESSIONS[token] = user_id
        _save_session_to_db(token, "worker", user_id)

        self.send_response(303)
        self.send_header("Location", "/worker")
        self.send_header(
            "Set-Cookie",
            f"portal_worker={token}; Path=/; HttpOnly; SameSite=Lax",
        )
        self.send_header(
            "Set-Cookie",
            "portal_session=; Path=/; HttpOnly; "
            "SameSite=Lax; Max-Age=0",
        )
        self.send_header(
            "Set-Cookie",
            "portal_admin=; Path=/; HttpOnly; "
            "SameSite=Lax; Max-Age=0",
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    # -----------------------------------------------------
    # VERIFY WORKER SESSION
    # -----------------------------------------------------

    def _is_authenticated_worker(self):
        token = self._cookie_value("portal_worker")
        user_id = WORKER_SESSIONS.get(token or "")

        if user_id is None:
            return False

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT U_Type, U_Status
                    FROM "User"
                    WHERE U_ID = ?
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Worker authentication database error:", error)
            return False

        if row is None:
            WORKER_SESSIONS.pop(token or "", None)
            return False

        account_type = str(row[0] or "").strip().casefold()
        status = str(row[1] or "").strip().casefold()

        return account_type in {"staff", "worker"} and status == "active"

    # -----------------------------------------------------
    # REGISTER NORMAL USER
    # -----------------------------------------------------

    def _register(self, form):
        school_id = normalize_school_id(self._field(form, "school_id"))
        password = self._field(form, "password")
        confirmation = self._field(form, "confirm_password")

        if (
            not is_valid_school_id(school_id)
            or not password
            or len(password) > 256
            or password != confirmation
        ):
            self._redirect("/register?error=invalid")
            return

        # The static Administrator ID cannot be registered.
        if school_id == STATIC_ADMIN_LOGIN_ID:
            self._redirect("/register?error=exists")
            return

        # Verify the school ID exists in the enrollment pre-registration database.
        if DUMMY_ACC_PATH.is_file():
            try:
                dummy_conn = sqlite3.connect(str(DUMMY_ACC_PATH), timeout=5)
                try:
                    found = dummy_conn.execute(
                        "SELECT 1 FROM Students WHERE UPPER(Student_School_ID) = UPPER(?) LIMIT 1",
                        (school_id,),
                    ).fetchone()
                finally:
                    dummy_conn.close()

                if not found:
                    self._redirect("/register?error=notfound")
                    return

            except sqlite3.Error as dummy_error:
                print("Dummy_Acc lookup error:", dummy_error)
                self._redirect("/register?error=invalid")
                return

        try:
            with database_connection() as connection:
                existing = connection.execute(
                    """
                    SELECT U_ID
                    FROM "User"
                    WHERE LOWER(U_SID) = LOWER(?)
                    LIMIT 1
                    """,
                    (school_id,),
                ).fetchone()

                if existing:
                    self._redirect("/register?error=exists")
                    return

                connection.execute(
                    """
                    INSERT INTO "User" (
                        U_Type,
                        U_SID,
                        U_Pass,
                        U_Status
                    )
                    VALUES ('User', ?, ?, 'Active')
                    """,
                    (school_id, hash_password(password)),
                )

        except sqlite3.Error as error:
            print("Registration database error:", error)
            self._redirect("/register?error=invalid")
            return

        self._redirect("/?registered=1")

    # -----------------------------------------------------
    # CREATE ADMIN / STAFF ACCOUNT (SHARED)
    # -----------------------------------------------------

    def _create_account(self, form, account_type, label):
        """Create an Admin or Staff account using a school/worker ID."""

        school_id = normalize_school_id(self._field(form, "school_id"))
        password = self._field(form, "password")

        if not is_valid_school_id(school_id):
            self._send_json({"error": SCHOOL_ID_ERROR}, 400)
            return

        if not is_dummy_worker_id(school_id):
            self._send_json({"error": WORKER_ID_ERROR}, 404)
            return

        if not password.strip():
            self._send_json({"error": "Password is required."}, 400)
            return

        if len(password) > 256:
            self._send_json(
                {"error": "Password must not exceed 256 characters."},
                400,
            )
            return

        if school_id == STATIC_ADMIN_LOGIN_ID:
            self._send_json({"error": "That ID is reserved."}, 409)
            return

        try:
            with database_connection() as connection:
                existing = connection.execute(
                    """
                    SELECT U_ID
                    FROM "User"
                    WHERE LOWER(U_SID) = LOWER(?)
                    LIMIT 1
                    """,
                    (school_id,),
                ).fetchone()

                if existing:
                    self._send_json(
                        {"error": "That ID is already registered."},
                        409,
                    )
                    return

                cursor = connection.execute(
                    """
                    INSERT INTO "User" (
                        U_Type,
                        U_SID,
                        U_Pass,
                        U_Status
                    )
                    VALUES (?, ?, ?, 'Active')
                    """,
                    (account_type, school_id, hash_password(password)),
                )

                new_id = cursor.lastrowid

            self._send_json(
                {
                    "success": True,
                    "message": f"{label} account created successfully.",
                    "account": {
                        "id": new_id,
                        "school_id": school_id,
                        "role": account_type,
                        "status": "Active",
                    },
                },
                201,
            )

        except sqlite3.Error as error:
            print(f"Add {account_type} database error: {error}")

            self._send_json(
                {
                    "error": (
                        f"Could not save the {label.lower()} account. "
                        "Check the server log."
                    )
                },
                500,
            )

    # -----------------------------------------------------
    # ADD SCHOLARSHIP HEAD ACCOUNT (SUPER ADMIN ONLY)
    # -----------------------------------------------------

    def _add_admin(self, form):
        if not self._is_super_admin():
            self._send_json(
                {"error": "Unauthorized. Super Admin access required."},
                401,
            )
            return

        self._create_account(form, "Head", "Scholarship Head")

    # -----------------------------------------------------
    # ADD STAFF USING WORKER ID (ADMIN)
    # -----------------------------------------------------

    def _add_staff(self, form):
        if not self._is_authenticated_admin():
            self._send_json(
                {"error": "Unauthorized. Admin access required."},
                401,
            )
            return

        self._create_account(form, "Staff", "Worker")

    # -----------------------------------------------------
    # STAFF DATA API
    # -----------------------------------------------------

    def _get_staff(self):
        """Return Staff accounts and their count as JSON."""

        if not self._is_authenticated_admin():
            self._send_json(
                {"error": "Unauthorized. Admin access required."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                rows = connection.execute(
                    """
                    SELECT U_ID, U_SID, U_Status
                    FROM "User"
                    WHERE LOWER(TRIM(U_Type)) = 'staff'
                    ORDER BY U_ID DESC
                    """
                ).fetchall()

            staff_members = [
                {
                    "id": row[0],
                    "school_id": row[1],
                    "status": row[2] or "Active",
                }
                for row in rows
            ]

            self._send_json(
                {
                    "staff": staff_members,
                    "totalStaff": len(staff_members),
                }
            )

        except sqlite3.Error as error:
            print("Staff data database error:", error)

            self._send_json(
                {"error": "Could not retrieve staff accounts."},
                500,
            )

    # -----------------------------------------------------
    # GRANTEES API
    # -----------------------------------------------------

    def _get_grantees(self):
        """Return every scholarship application to Admin and Worker accounts.

        Records are read directly from the scholarship tables
        (Admin_Scholar, Other_Relative, Sport&Ath_Scholar, UniFast_Scholar,
        Working_Scholar and Academic_Scholar) and joined with "User" to get
        the student's school ID.
        """

        is_admin = self._is_authenticated_admin()

        worker_token = self._cookie_value("portal_worker")
        worker_user_id = WORKER_SESSIONS.get(worker_token or "")

        is_worker = (
            worker_user_id is not None
            and self._is_authenticated_worker()
        )

        if not is_admin and not is_worker:
            self._send_json(
                {"error": "Unauthorized. Admin or Worker access required."},
                401,
            )
            return

        try:
            grantees = collect_grantee_records()
        except sqlite3.Error as error:
            print("Grantees API database error:", error)

            self._send_json(
                {
                    "error": "Could not retrieve grantee records.",
                    "details": str(error),
                },
                500,
            )
            return

        approved_count = sum(
            1 for record in grantees
            if record["status"].casefold() == "approved"
        )

        pending_count = sum(
            1 for record in grantees
            if record["status"].casefold() in {"pending", "pending review"}
        )

        self._send_json(
            {
                "grantees": grantees,
                "totalGrantees": len(grantees),
                "approved": approved_count,
                "pending": pending_count,
            }
        )

    def _get_announcements(self):
        """Return the newest announcements the viewer may see.

        Admin and worker accounts see everything. Students see "All"
        announcements plus those aimed at their active scholarship.
        """

        is_staff = (
            self._is_authenticated_admin()
            or self._is_authenticated_worker()
        )
        user_id = self._authenticated_user_id()

        if not is_staff and user_id is None:
            self._send_json(
                {"error": "Unauthorized. Please sign in."},
                401,
            )
            return

        viewer_sid = None

        try:
            with database_connection() as connection:
                query = (
                    "SELECT A_ID, A_Title, A_Body, A_Author, A_Created, "
                    "A_Audience FROM Announcement"
                )
                params = ()

                if not is_staff:
                    audiences = ["All"] + student_program_names(
                        connection, user_id
                    )
                    placeholders = ", ".join("?" for _ in audiences)
                    query += (
                        " WHERE COALESCE(A_Audience, 'All') "
                        f"IN ({placeholders})"
                    )
                    params = tuple(audiences)

                    viewer = connection.execute(
                        'SELECT U_SID FROM "User" WHERE U_ID = ?',
                        (user_id,),
                    ).fetchone()
                    viewer_sid = viewer[0] if viewer else None

                query += " ORDER BY A_ID DESC LIMIT 50"

                rows = connection.execute(query, params).fetchall()

        except sqlite3.Error as error:
            print("Announcements database error:", error)

            self._send_json(
                {"error": "Could not load announcements."},
                500,
            )
            return

        self._send_json(
            {
                "announcements": [
                    {
                        "id": row[0],
                        "title": row[1],
                        "body": row[2],
                        "author": row[3] or "Admin",
                        "createdAt": row[4] or "",
                        "audience": row[5] or "All",
                    }
                    for row in rows
                ],
                "viewerSid": viewer_sid,
            }
        )

    def _post_announcement(self, form):
        """Publish a new announcement. Admin accounts only."""

        if not self._is_authenticated_admin():
            self._send_json(
                {"error": "Unauthorized. Admin access required."},
                401,
            )
            return

        title = (self._field(form, "title") or "").strip()
        body = (self._field(form, "message") or "").strip()

        if not title:
            self._send_json(
                {"error": "Enter an announcement title."},
                400,
            )
            return

        if not body:
            self._send_json(
                {"error": "Enter the announcement message."},
                400,
            )
            return

        if len(title) > MAX_ANNOUNCEMENT_TITLE:
            self._send_json(
                {
                    "error": (
                        "Keep the title under "
                        f"{MAX_ANNOUNCEMENT_TITLE} characters."
                    )
                },
                400,
            )
            return

        if len(body) > MAX_ANNOUNCEMENT_BODY:
            self._send_json(
                {
                    "error": (
                        "Keep the message under "
                        f"{MAX_ANNOUNCEMENT_BODY} characters."
                    )
                },
                400,
            )
            return

        raw_audience = (self._field(form, "audience") or "All").strip()
        audience = next(
            (
                name
                for name in ANNOUNCEMENT_AUDIENCES
                if name.casefold() == raw_audience.casefold()
            ),
            None,
        )

        if audience is None:
            self._send_json(
                {"error": "Choose a valid announcement audience."},
                400,
            )
            return

        try:
            with database_connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO Announcement
                        (A_Title, A_Body, A_Author, A_Audience)
                    VALUES (?, ?, ?, ?)
                    """,
                    (title, body, "Admin", audience),
                )
                announcement_id = cursor.lastrowid

        except sqlite3.Error as error:
            print("Announcement database error:", error)

            self._send_json(
                {"error": "Could not post the announcement."},
                500,
            )
            return

        self._send_json(
            {
                "success": True,
                "id": announcement_id,
                "message": "Announcement posted.",
            }
        )

    def _get_messages(self):
        """Return a student's private messages, or a worker's thread.

        Students receive every message addressed to them. Workers must pass
        ?id=<dashboard record id> (for example admin-3) and receive the
        conversation for that student and scholarship program.
        """

        student_id = self._authenticated_user_id()
        worker_id = WORKER_SESSIONS.get(
            self._cookie_value("portal_worker") or ""
        )

        if student_id is not None:
            try:
                with database_connection() as connection:
                    rows = connection.execute(
                        """
                        SELECT
                            PM_ID,
                            PM_Worker_ID,
                            PM_Worker_Name,
                            PM_Program,
                            PM_Sender,
                            PM_Body,
                            PM_Attachment_URL,
                            PM_Attachment_Name,
                            PM_Created
                        FROM Private_Message
                        WHERE PM_Student_ID = ?
                        ORDER BY PM_ID ASC
                        LIMIT 200
                        """,
                        (student_id,),
                    ).fetchall()

            except sqlite3.Error as error:
                print("Private messages lookup error:", error)
                self._send_json(
                    {"error": "Could not load your messages."},
                    500,
                )
                return

            self._send_json(
                {
                    "messages": [
                        {
                            "id": row[0],
                            "workerId": row[1],
                            "workerName": row[2] or "Scholarship Staff",
                            "program": row[3],
                            "sender": row[4],
                            "body": row[5] or "",
                            "attachmentUrl": row[6] or "",
                            "attachmentName": row[7] or "",
                            "createdAt": row[8] or "",
                        }
                        for row in rows
                    ]
                }
            )
            return

        if worker_id is None or not self._is_authenticated_worker():
            self._send_json(
                {"error": "Unauthorized. Please sign in."},
                401,
            )
            return

        query = parse_qs(urlsplit(self.path).query)
        record_key = (query.get("id") or [""])[0].strip()

        try:
            record = resolve_grantee_record(record_key)
        except sqlite3.Error as error:
            print("Private message record lookup error:", error)
            self._send_json(
                {"error": "Could not open this conversation."},
                500,
            )
            return

        if record is None:
            self._send_json(
                {"error": "Application not found."},
                404,
            )
            return

        try:
            with database_connection() as connection:
                connection.execute(
                    """
                    UPDATE Private_Message
                    SET PM_Worker_Read = 1
                    WHERE PM_Student_ID = ?
                      AND PM_Program = ?
                      AND LOWER(PM_Sender) = 'student'
                      AND COALESCE(PM_Worker_Read, 0) = 0
                    """,
                    (record["user_id"], record["program"]),
                )

                rows = connection.execute(
                    """
                    SELECT
                        PM_ID,
                        PM_Sender,
                        PM_Worker_Name,
                        PM_Body,
                        PM_Attachment_URL,
                        PM_Attachment_Name,
                        PM_Created
                    FROM Private_Message
                    WHERE PM_Student_ID = ?
                      AND PM_Program = ?
                    ORDER BY PM_ID ASC
                    LIMIT 200
                    """,
                    (record["user_id"], record["program"]),
                ).fetchall()

                student = connection.execute(
                    'SELECT U_SID FROM "User" WHERE U_ID = ?',
                    (record["user_id"],),
                ).fetchone()

        except sqlite3.Error as error:
            print("Private message thread lookup error:", error)
            self._send_json(
                {"error": "Could not open this conversation."},
                500,
            )
            return

        self._send_json(
            {
                "studentId": student[0] if student else "",
                "program": record["program"],
                "messages": [
                    {
                        "id": row[0],
                        "sender": row[1],
                        "workerName": row[2] or "Scholarship Staff",
                        "body": row[3] or "",
                        "attachmentUrl": row[4] or "",
                        "attachmentName": row[5] or "",
                        "createdAt": row[6] or "",
                    }
                    for row in rows
                ],
            }
        )

    def _post_message(self, form):
        """Send a private message from a worker to a student, or reply."""

        body = str(self._field(form, "message") or "").strip()
        attachment_data = str(self._field(form, "attachment_file") or "").strip()
        attachment_orig_name = str(
            self._field(form, "attachment_name") or ""
        ).strip()

        if not body and not attachment_data:
            self._send_json(
                {"error": "Write a message or attach a file before sending."},
                400,
            )
            return

        if len(body) > MAX_MESSAGE_BODY:
            self._send_json(
                {
                    "error": (
                        "Keep the message under "
                        f"{MAX_MESSAGE_BODY} characters."
                    )
                },
                400,
            )
            return

        attachment_url = None
        attachment_name = None

        if attachment_data:
            try:
                attachment_url, attachment_name, attach_error = (
                    decode_message_attachment(
                        attachment_data,
                        attachment_orig_name,
                    )
                )
            except OSError as error:
                print("Message attachment save error:", error)
                self._send_json(
                    {"error": "Could not save the attached file."},
                    500,
                )
                return

            if attach_error:
                self._send_json({"error": attach_error}, 400)
                return

        student_id = self._authenticated_user_id()

        if student_id is not None:
            try:
                worker_id = int(
                    self._field(form, "worker_id").strip()
                )
            except ValueError:
                worker_id = 0

            requested_program = str(
                self._field(form, "program") or ""
            ).strip()

            program = next(
                (
                    source["program"]
                    for source in GRANTEE_SOURCES
                    if source["program"].casefold()
                    == requested_program.casefold()
                ),
                None,
            )

            if not worker_id or program is None:
                self._send_json(
                    {"error": "Choose the conversation to reply to."},
                    400,
                )
                return

            try:
                with database_connection() as connection:
                    thread = connection.execute(
                        """
                        SELECT PM_Worker_Name
                        FROM Private_Message
                        WHERE PM_Student_ID = ?
                          AND PM_Worker_ID = ?
                          AND PM_Program = ?
                        LIMIT 1
                        """,
                        (student_id, worker_id, program),
                    ).fetchone()

                    if thread is None:
                        self._send_json(
                            {
                                "error": (
                                    "This conversation is not available."
                                )
                            },
                            404,
                        )
                        return

                    cursor = connection.execute(
                        """
                        INSERT INTO Private_Message (
                            PM_Student_ID,
                            PM_Worker_ID,
                            PM_Worker_Name,
                            PM_Program,
                            PM_Sender,
                            PM_Body,
                            PM_Attachment_URL,
                            PM_Attachment_Name,
                            PM_Worker_Read
                        )
                        VALUES (?, ?, ?, ?, 'student', ?, ?, ?, 0)
                        """,
                        (
                            student_id,
                            worker_id,
                            thread[0] or "Scholarship Staff",
                            program,
                            body,
                            attachment_url,
                            attachment_name,
                        ),
                    )
                    message_id = cursor.lastrowid

            except sqlite3.Error as error:
                print("Student message database error:", error)
                self._send_json(
                    {"error": "Could not send your message."},
                    500,
                )
                return

            self._send_json(
                {
                    "success": True,
                    "message": "Message sent.",
                    "id": message_id,
                    "attachmentUrl": attachment_url or "",
                    "attachmentName": attachment_name or "",
                }
            )
            return

        worker_id = WORKER_SESSIONS.get(
            self._cookie_value("portal_worker") or ""
        )

        if worker_id is None or not self._is_authenticated_worker():
            self._send_json(
                {"error": "Unauthorized. Please sign in."},
                401,
            )
            return

        try:
            record = resolve_grantee_record(
                self._field(form, "id").strip()
            )
        except sqlite3.Error as error:
            print("Private message record lookup error:", error)
            self._send_json(
                {"error": "Could not send your message."},
                500,
            )
            return

        if record is None:
            self._send_json(
                {"error": "Application not found."},
                404,
            )
            return

        try:
            with database_connection() as connection:
                worker = connection.execute(
                    'SELECT U_SID FROM "User" WHERE U_ID = ?',
                    (worker_id,),
                ).fetchone()
                worker_name = (
                    str(worker[0]).strip()
                    if worker and worker[0]
                    else f"Worker {worker_id}"
                )

                connection.execute(
                    """
                    UPDATE Private_Message
                    SET PM_Worker_Read = 1
                    WHERE PM_Student_ID = ?
                      AND PM_Program = ?
                      AND LOWER(PM_Sender) = 'student'
                      AND COALESCE(PM_Worker_Read, 0) = 0
                    """,
                    (record["user_id"], record["program"]),
                )

                cursor = connection.execute(
                    """
                    INSERT INTO Private_Message (
                        PM_Student_ID,
                        PM_Worker_ID,
                        PM_Worker_Name,
                        PM_Program,
                        PM_Sender,
                        PM_Body,
                        PM_Attachment_URL,
                        PM_Attachment_Name,
                        PM_Worker_Read
                    )
                    VALUES (?, ?, ?, ?, 'worker', ?, ?, ?, 1)
                    """,
                    (
                        record["user_id"],
                        worker_id,
                        worker_name,
                        record["program"],
                        body,
                        attachment_url,
                        attachment_name,
                    ),
                )
                message_id = cursor.lastrowid

        except sqlite3.Error as error:
            print("Worker message database error:", error)
            self._send_json(
                {"error": "Could not send your message."},
                500,
            )
            return

        self._send_json(
            {
                "success": True,
                "message": "Message sent.",
                "id": message_id,
            }
        )

    def _export_grantees_excel(self, form):
        """Download the filtered All Grantees list as an Excel workbook.

        Columns follow the dashboard table: row number, student name,
        student ID, grant program and status.
        """

        if not self._is_authenticated_admin():
            self._send_json(
                {"error": "Unauthorized. Admin access required."},
                401,
            )
            return

        program = (self._field(form, "program") or "all").strip()
        status = (self._field(form, "status") or "all").strip()
        status_key = status.casefold()

        program_names = {
            source["program"] for source in GRANTEE_SOURCES
        }

        if program != "all" and program not in program_names:
            self._send_json(
                {"error": "Choose a valid scholarship."},
                400,
            )
            return

        if status_key != "all" and status_key not in {
            "pending",
            "eligible",
            "approved",
            "rejected",
            "halted",
        }:
            self._send_json({"error": "Choose a valid status."}, 400)
            return

        try:
            records = collect_grantee_records()
        except sqlite3.Error as error:
            print("Grantee export database error:", error)
            self._send_json(
                {"error": "Could not read grantee records."},
                500,
            )
            return

        if program != "all":
            records = [
                record
                for record in records
                if record["program"] == program
            ]

        if status_key != "all":
            records = [
                record
                for record in records
                if record["status"].casefold() == status_key
            ]

        if not records:
            self._send_json(
                {"error": "No applications match those filters."},
                404,
            )
            return

        try:
            import io

            from openpyxl import Workbook
            from openpyxl.styles import Alignment, Border, Font
            from openpyxl.styles import PatternFill, Side

        except ImportError:
            self._send_json(
                {
                    "error": (
                        "Excel export is unavailable on this server. "
                        "Install openpyxl and restart the server."
                    )
                },
                500,
            )
            return

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = (
            "All Grantees" if program == "all" else program[:31].strip()
        )

        sheet.append(
            ["#", "Student Name", "Student ID", "Grant Program", "Status"]
        )

        for index, record in enumerate(records, start=1):
            sheet.append(
                [
                    index,
                    record["name"],
                    record["studentId"],
                    record["program"],
                    record["status"],
                ]
            )

        header_fill = PatternFill("solid", fgColor="922B21")
        header_font = Font(bold=True, color="FFFFFF")
        thin = Side(style="thin", color="D9CFCC")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.border = border
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center",
            )

        for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row):
            for cell in row:
                cell.border = border
                cell.alignment = Alignment(vertical="center")

        for row in sheet.iter_rows(
            min_row=2,
            max_row=sheet.max_row,
            min_col=1,
            max_col=1,
        ):
            row[0].alignment = Alignment(
                horizontal="center",
                vertical="center",
            )

        for column, width in {
            "A": 6,
            "B": 30,
            "C": 18,
            "D": 42,
            "E": 12,
        }.items():
            sheet.column_dimensions[column].width = width

        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:E{sheet.max_row}"

        buffer = io.BytesIO()
        workbook.save(buffer)
        content = buffer.getvalue()

        filename = "SCC_Grantee_List"

        if program != "all":
            slug = re.sub(r"[^A-Za-z0-9]+", "_", program).strip("_")
            filename += "_" + slug[:40]

        if status_key != "all":
            filename += "_" + status_key.capitalize()

        filename += ".xlsx"

        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/vnd.openxmlformats-officedocument"
            ".spreadsheetml.sheet",
        )
        self.send_header("Content-Length", str(len(content)))
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="{filename}"',
        )
        self.send_header("X-Record-Count", str(len(records)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        self.wfile.write(content)

    # -----------------------------------------------------
    # UPDATE APPLICATION STATUS (WORKER / ADMIN)
    # -----------------------------------------------------

    def _update_grantee_status(self, form):
        """Change the status of one scholarship application.

        Workers screen applications: they may only mark a Pending
        application as Eligible or Incomplete. Admins make the final
        decision: they can approve an Eligible application, reject a
        Pending or Eligible one, and halt the scholarship of an Approved
        grantee.

        The dashboards send the record id built by _get_grantees
        (for example "admin-3" or "academic-5") and the new status.
        """

        is_admin = self._is_authenticated_admin()
        is_worker = not is_admin and self._is_authenticated_worker()

        if not is_admin and not is_worker:
            self._send_json(
                {"error": "Unauthorized. Admin or Worker access required."},
                401,
            )
            return

        record_id = self._field(form, "id").strip()
        status_key = self._field(form, "status").strip().casefold()

        new_status = {
            "incomplete": "Incomplete",
            "eligible": "Eligible",
            "approved": "Approved",
            "rejected": "Rejected",
            "halted": "Halted",
        }.get(status_key)

        if new_status is None:
            self._send_json(
                {
                    "error": (
                        "Status must be Incomplete, Eligible, Approved, "
                        "Rejected or Halted."
                    )
                },
                400,
            )
            return

        if is_worker and new_status not in {"Eligible", "Incomplete"}:
            self._send_json(
                {
                    "error": (
                        "Workers can only mark applications as Eligible "
                        "or Incomplete."
                    )
                },
                403,
            )
            return

        if is_admin and new_status in {"Eligible", "Incomplete"}:
            self._send_json(
                {
                    "error": (
                        "Only workers can mark applications as Eligible "
                        "or Incomplete."
                    )
                },
                403,
            )
            return

        code, _separator, number = record_id.rpartition("-")

        source = next(
            (item for item in GRANTEE_SOURCES if item["code"] == code),
            None,
        )

        if source is None or not number.isdigit():
            self._send_json(
                {"error": "Invalid application ID."},
                400,
            )
            return

        allowed_from, transition_error = STATUS_TRANSITIONS[new_status]

        try:
            with database_connection() as connection:
                table_names = {
                    row[0].casefold(): row[0]
                    for row in connection.execute(
                        """
                        SELECT name
                        FROM sqlite_master
                        WHERE type = 'table'
                        """
                    ).fetchall()
                }

                actual_table = table_names.get(source["table"].casefold())

                if actual_table is None:
                    self._send_json(
                        {
                            "error": (
                                f'The "{source["table"]}" table does not '
                                "exist in the database."
                            )
                        },
                        404,
                    )
                    return

                placeholders = ", ".join("?" for _ in allowed_from)

                current = connection.execute(
                    f'SELECT t.status, u.U_SID '
                    f'FROM "{actual_table}" AS t '
                    'LEFT JOIN "User" AS u ON u.U_ID = t.U_ID '
                    f'WHERE t."{source["id_column"]}" = ?',
                    (int(number),),
                ).fetchone()

                # Table and column names come from GRANTEE_SOURCES,
                # never from user input. The WHERE clause makes sure the
                # application is in a status the change is allowed from.
                cursor = connection.execute(
                    f'UPDATE "{actual_table}" SET status = ? '
                    f'WHERE "{source["id_column"]}" = ? '
                    "AND LOWER(COALESCE(status, 'pending')) "
                    f"IN ({placeholders})",
                    (new_status, int(number), *allowed_from),
                )

                if cursor.rowcount == 0:
                    exists = connection.execute(
                        f'SELECT 1 FROM "{actual_table}" '
                        f'WHERE "{source["id_column"]}" = ?',
                        (int(number),),
                    ).fetchone()

                    if exists:
                        self._send_json({"error": transition_error}, 409)
                    else:
                        self._send_json(
                            {"error": "That application no longer exists."},
                            404,
                        )
                    return

                if is_admin:
                    log_admin_decision(
                        connection,
                        self._admin_role(),
                        current[1] if current else "",
                        source["program"],
                        current[0] if current else "",
                        new_status,
                        "Dashboard",
                    )

            messages = {
                "Incomplete": (
                    "Application marked as Incomplete. The student can now "
                    "update and resubmit it."
                ),
                "Eligible": "Application marked as Eligible.",
                "Approved": "Application approved successfully.",
                "Rejected": "Application rejected.",
                "Halted": "Scholarship halted. The student is no longer a grantee.",
            }

            self._send_json(
                {
                    "success": True,
                    "message": messages[new_status],
                    "application": {
                        "id": record_id,
                        "status": new_status,
                    },
                }
            )

        except sqlite3.Error as error:
            print("Update grantee status database error:", error)

            self._send_json(
                {"error": "Could not update the application status."},
                500,
            )

    def _approve_grantees_from_excel(self):
        """Apply Approve/Reject decisions from an uploaded workbook.

        The admin uploads a workbook (the generated grantee list works)
        and every Student ID is matched against the UniFAST
        applications. A row whose Status reads "Approved" sets a
        Pending or Eligible application to Approved; a row whose
        Status reads "Rejected" sets it to Rejected. Rows that already
        hold the requested status are counted, while final statuses
        that differ (Approved vs Rejected, or Halted) stay unchanged.
        """

        if not self._is_authenticated_admin():
            self._send_json(
                {"error": "Unauthorized. Admin access required."},
                401,
            )
            return

        form = self._read_json(MAX_EXCEL_APPROVE_FORM_BYTES)

        if form is None:
            return

        # _read_json returns a plain dict, not the _field() lists.
        program = str(form.get("program") or "").strip()

        sources = [
            source
            for source in GRANTEE_SOURCES
            if source["program"].casefold() == program.casefold()
        ]

        if len(sources) != 1 or sources[0]["code"] != "unifast":
            self._send_json(
                {
                    "error": (
                        "Excel Based Approve is only available for the "
                        "UniFAST scholarship."
                    )
                },
                400,
            )
            return

        source = sources[0]
        payload = form.get("data")

        if not isinstance(payload, str) or not payload.strip():
            self._send_json(
                {"error": "Attach the Excel file to approve."},
                400,
            )
            return

        try:
            workbook_bytes = base64.b64decode(
                payload.strip(),
                validate=True,
            )
        except (binascii.Error, ValueError):
            self._send_json(
                {"error": "The file could not be read."},
                400,
            )
            return

        if not workbook_bytes:
            self._send_json(
                {"error": "The file could not be read."},
                400,
            )
            return

        if len(workbook_bytes) > MAX_EXCEL_APPROVE_BYTES:
            self._send_json(
                {"error": "That workbook is larger than 5 MB."},
                400,
            )
            return

        decisions = excel_status_decisions(workbook_bytes)

        if decisions is None:
            self._send_json(
                {
                    "error": (
                        "The file could not be read as an Excel "
                        "workbook. Upload the generated .xlsx file."
                    )
                },
                400,
            )
            return

        if not decisions:
            self._send_json(
                {
                    "error": (
                        'No rows with an "Approved" or "Rejected" '
                        "status were found in the file."
                    )
                },
                400,
            )
            return

        applied = {"approved": 0, "rejected": 0}
        already = {"approved": 0, "rejected": 0}
        unchanged = 0
        unmatched = 0

        try:
            with database_connection() as connection:
                table_names = {
                    row[0].casefold(): row[0]
                    for row in connection.execute(
                        """
                        SELECT name
                        FROM sqlite_master
                        WHERE type = 'table'
                        """
                    ).fetchall()
                }

                actual_table = table_names.get(
                    source["table"].casefold()
                )

                if actual_table is None:
                    self._send_json(
                        {"error": "The scholarship table was not found."},
                        500,
                    )
                    return

                id_column = source["id_column"]

                for student_key, target in decisions.items():
                    target_key = target.casefold()

                    # Table and column names come from GRANTEE_SOURCES,
                    # never from user input.
                    rows = connection.execute(
                        f'SELECT t."{id_column}", '
                        "LOWER(COALESCE(t.status, 'pending')), "
                        "u.U_SID "
                        f'FROM "{actual_table}" AS t '
                        'JOIN "User" AS u ON u.U_ID = t.U_ID '
                        "WHERE LOWER(TRIM(u.U_SID)) = ?",
                        (student_key,),
                    ).fetchall()

                    if not rows:
                        unmatched += 1
                        continue

                    for record_id, current_status, sid in rows:
                        if current_status == target_key:
                            already[target_key] += 1
                        elif current_status in {"pending", "eligible"}:
                            cursor = connection.execute(
                                f'UPDATE "{actual_table}" SET status = ? '
                                f'WHERE "{id_column}" = ?',
                                (target, record_id),
                            )
                            applied[target_key] += cursor.rowcount

                            if cursor.rowcount:
                                log_admin_decision(
                                    connection,
                                    self._admin_role(),
                                    sid,
                                    source["program"],
                                    current_status.capitalize(),
                                    target,
                                    "Excel Upload",
                                )

                        else:
                            unchanged += 1

        except sqlite3.Error as error:
            print("Excel approval database error:", error)

            self._send_json(
                {"error": "Could not approve the applications."},
                500,
            )
            return

        def count_label(count, singular, plural_word):
            return f"{count} {singular if count == 1 else plural_word}"

        def applied_phrase(action, count):
            return (
                f"{action} "
                f"{count_label(count, 'application', 'applications')}"
            )

        changes = []

        if applied["approved"]:
            changes.append(applied_phrase("approved", applied["approved"]))

        if applied["rejected"]:
            changes.append(applied_phrase("rejected", applied["rejected"]))

        if changes:
            message_parts = [" and ".join(changes).capitalize() + "."]
        else:
            message_parts = ["No applications changed status."]

        for target_key, label in (
            ("approved", "approved"),
            ("rejected", "rejected"),
        ):
            count = already[target_key]

            if count:
                message_parts.append(
                    f"{count} {'was' if count == 1 else 'were'} "
                    f"already {label}."
                )

        if unchanged:
            message_parts.append(
                f"{count_label(unchanged, 'application', 'applications')} "
                "already had a final status and "
                f"{'was' if unchanged == 1 else 'were'} left unchanged."
            )

        if unmatched:
            message_parts.append(
                f"{count_label(unmatched, 'student ID had', 'student IDs had')} "
                "no matching application."
            )

        self._send_json(
            {
                "success": True,
                "approved": applied["approved"],
                "rejected": applied["rejected"],
                "alreadyApproved": already["approved"],
                "alreadyRejected": already["rejected"],
                "unchanged": unchanged,
                "unmatched": unmatched,
                "message": " ".join(message_parts),
            }
        )

    # -----------------------------------------------------
    # AI STUDENT GUIDE
    # -----------------------------------------------------

    def _read_json(self, max_bytes):
        """Read a JSON object body. Sends a JSON error and returns None."""

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0

        if length <= 0 or length > max_bytes:
            self._send_json({"error": "Invalid request size."}, 400)
            return None

        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "Invalid request."}, 400)
            return None

        if not isinstance(data, dict):
            self._send_json({"error": "Invalid request."}, 400)
            return None

        return data

    def _ai_chat(self):
        if self._authenticated_user_id() is None:
            self._send_json(
                {"error": "Unauthorized. Please sign in to use the guide."},
                401,
            )
            return

        if not ai_api_key():
            self._send_json(
                {
                    "error": (
                        "The portal guide is not configured. Set the "
                        "GEMINI_API_KEY environment variable and "
                        "restart the server."
                    )
                },
                503,
            )
            return

        data = self._read_json(AI_MAX_REQUEST_BYTES)

        if data is None:
            return

        messages = data.get("messages")

        if not isinstance(messages, list):
            self._send_json({"error": "Invalid request."}, 400)
            return

        history = []
        final_item = messages[-1] if messages else None

        for item in messages[-AI_MAX_HISTORY_MESSAGES:]:
            if not isinstance(item, dict):
                continue

            role = item.get("role")
            content = item.get("content")

            if role not in ("user", "assistant"):
                continue

            if not isinstance(content, str):
                content = ""

            entry = {
                "role": role,
                "content": content.strip()[:AI_MAX_MESSAGE_CHARS],
            }

            # Only the newest message may carry an image.
            if item is final_item and role == "user" and item.get("image"):
                try:
                    entry["image"] = ai_inline_image(item["image"])
                except AIError as error:
                    self._send_json({"error": str(error)}, 400)
                    return

            if entry["content"] or entry.get("image"):
                history.append(entry)

        # The conversation must start and end with the student.
        while history and history[0]["role"] != "user":
            history.pop(0)

        if not history or history[-1]["role"] != "user":
            self._send_json({"error": "Send a message first."}, 400)
            return

        try:
            reply = run_ai_guide(history)
        except AIError as error:
            self._send_json({"error": str(error)}, 502)
            return

        self._send_json({"reply": reply})

    # -----------------------------------------------------
    # SUPER ADMIN DATA API
    # -----------------------------------------------------

    def _get_admin_data(self):
        if not self._is_super_admin():
            self._send_json(
                {
                    "error": (
                        "Unauthorized. Super Admin access required."
                    )
                },
                401,
            )
            return

        try:
            with database_connection() as connection:
                admins = connection.execute(
                    """
                    SELECT U_ID, U_SID, U_Status
                    FROM "User"
                    WHERE LOWER(TRIM(U_Type)) IN ('head', 'admin', 'administrator')
                    ORDER BY U_ID DESC
                    """
                ).fetchall()

            self._send_json(
                {
                    "admins": [
                        {
                            "id": row[0],
                            "school_id": row[1],
                            "role": "Scholarship Head",
                            "status": row[2] or "Active",
                        }
                        for row in admins
                    ],
                    "totalAdmins": len(admins),
                }
            )

        except sqlite3.Error as error:
            print("Admin data database error:", error)

            self._send_json(
                {"error": "Could not retrieve dashboard data."},
                500,
            )

    # -----------------------------------------------------
    # SYSTEM MONITORING AND MAINTENANCE (ADMINISTRATOR ONLY)
    # -----------------------------------------------------

    def _system_guard(self):
        if not self._is_super_admin():
            self._send_json(
                {"error": "Unauthorized. Administrator access required."},
                401,
            )
            return False

        return True

    @staticmethod
    def _admin_actor_label():
        return f"{STATIC_ADMIN_LOGIN_ID} (Administrator)"

    def _system_overview(self):
        if not self._system_guard():
            return

        try:
            with database_connection() as connection:
                type_counts = {}

                for account_type, count in connection.execute(
                    'SELECT LOWER(TRIM(U_Type)), COUNT(*) '
                    'FROM "User" GROUP BY 1'
                ).fetchall():
                    type_counts[str(account_type or "")] = count

                active_accounts = connection.execute(
                    'SELECT COUNT(*) FROM "User" '
                    "WHERE LOWER(TRIM(U_Status)) = 'active'"
                ).fetchone()[0]

                status_counts = {}

                for source in GRANTEE_SOURCES:
                    try:
                        rows = connection.execute(
                            f'SELECT LOWER(TRIM(status)), COUNT(*) '
                            f'FROM "{source["table"]}" GROUP BY 1'
                        ).fetchall()
                    except sqlite3.Error:
                        continue

                    for status, count in rows:
                        key = str(status or "pending")
                        status_counts[key] = status_counts.get(key, 0) + count

                table_rows = []

                for (name,) in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall():
                    try:
                        count = connection.execute(
                            f'SELECT COUNT(*) FROM "{name}"'
                        ).fetchone()[0]
                    except sqlite3.Error:
                        count = 0

                    table_rows.append({"name": name, "rows": count})

        except sqlite3.Error as error:
            print("System overview database error:", error)
            self._send_json(
                {"error": "Could not read system statistics."},
                500,
            )
            return

        try:
            database_size = DATABASE_PATH.stat().st_size
        except OSError:
            database_size = 0

        students = type_counts.get("user", 0)
        admins = (
            type_counts.get("admin", 0)
            + type_counts.get("administrator", 0)
            + type_counts.get("head", 0)
        )
        staff = (
            type_counts.get("staff", 0)
            + type_counts.get("worker", 0)
        )

        self._send_json(
            {
                "maintenance": maintenance_state(),
                "stats": {
                    "totalAccounts": sum(type_counts.values()),
                    "students": students,
                    "admins": admins,
                    "staff": staff,
                    "activeAccounts": active_accounts,
                    "applications": {
                        "total": sum(status_counts.values()),
                        "pending": status_counts.get("pending", 0),
                        "approved": status_counts.get("approved", 0),
                        "rejected": status_counts.get("rejected", 0),
                        "halted": status_counts.get("halted", 0),
                    },
                    "activeSessions": {
                        "students": len(SESSIONS),
                        "workers": len(WORKER_SESSIONS),
                        "admins": len(ADMIN_SESSIONS),
                        "total": (
                            len(SESSIONS)
                            + len(WORKER_SESSIONS)
                            + len(ADMIN_SESSIONS)
                        ),
                    },
                },
                "database": {
                    "sizeBytes": database_size,
                    "sizeLabel": format_size(database_size),
                    "path": DATABASE_PATH.name,
                    "tables": table_rows,
                },
                "server": {
                    "startedAt": datetime.fromtimestamp(
                        SERVER_STARTED_AT
                    ).strftime("%Y-%m-%d %H:%M:%S"),
                    "uptimeSeconds": int(time.time() - SERVER_STARTED_AT),
                },
            }
        )

    def _system_tables(self):
        if not self._system_guard():
            return

        try:
            with database_connection() as connection:
                names = [
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type = 'table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                    ).fetchall()
                ]

                tables = []

                for name in names:
                    columns = [
                        row[1]
                        for row in connection.execute(
                            f'PRAGMA table_info("{name}")'
                        ).fetchall()
                    ]

                    try:
                        count = connection.execute(
                            f'SELECT COUNT(*) FROM "{name}"'
                        ).fetchone()[0]
                    except sqlite3.Error:
                        count = 0

                    tables.append(
                        {"name": name, "rows": count, "columns": columns}
                    )

        except sqlite3.Error as error:
            print("System tables database error:", error)
            self._send_json({"error": "Could not list database tables."}, 500)
            return

        self._send_json({"tables": tables})

    def _system_table_data(self):
        if not self._system_guard():
            return

        query = parse_qs(urlsplit(self.path).query)
        requested = (query.get("table") or [""])[0].strip()

        try:
            limit = int((query.get("limit") or ["300"])[0])
        except ValueError:
            limit = 300

        limit = max(1, min(limit, 500))

        try:
            with database_connection() as connection:
                names = {
                    row[0].casefold(): row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type = 'table' "
                        "AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                }

                table_name = names.get(requested.casefold())

                if table_name is None:
                    self._send_json({"error": "Unknown table."}, 404)
                    return

                columns = [
                    row[1]
                    for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                ]

                total = connection.execute(
                    f'SELECT COUNT(*) FROM "{table_name}"'
                ).fetchone()[0]

                rows = connection.execute(
                    f'SELECT * FROM "{table_name}" '
                    f"ORDER BY rowid DESC LIMIT ?",
                    (limit,),
                ).fetchall()

        except sqlite3.Error as error:
            print("System table data error:", error)
            self._send_json({"error": "Could not read table data."}, 500)
            return

        lowered_columns = [column.casefold() for column in columns]
        records = []

        for row in rows:
            values = []

            for index, value in enumerate(row):
                column = lowered_columns[index] if index < len(
                    lowered_columns
                ) else ""

                if isinstance(value, bytes):
                    value = "[binary data]"
                elif column == "u_pass" and value:
                    value = "\u2022" * 8
                elif (
                    table_name.casefold() == "portal_sessions"
                    and column == "token"
                    and value
                ):
                    value = f"{str(value)[:6]}\u2026"

                values.append(value)

            records.append(values)

        self._send_json(
            {
                "table": table_name,
                "columns": columns,
                "rows": records,
                "total": total,
                "limit": limit,
                "truncated": total > len(records),
            }
        )

    def _system_maintenance_log(self):
        if not self._system_guard():
            return

        try:
            with database_connection() as connection:
                rows = connection.execute(
                    "SELECT L_ID, L_Time, Actor, Action, Details "
                    "FROM Maintenance_Log ORDER BY L_ID DESC LIMIT 100"
                ).fetchall()
        except sqlite3.Error as error:
            print("Maintenance log database error:", error)
            self._send_json(
                {"error": "Could not read the maintenance log."},
                500,
            )
            return

        self._send_json(
            {
                "entries": [
                    {
                        "id": row[0],
                        "time": row[1] or "",
                        "actor": row[2] or "",
                        "action": row[3] or "",
                        "details": row[4] or "",
                    }
                    for row in rows
                ]
            }
        )

    def _post_system_maintenance(self, form):
        if not self._system_guard():
            return

        action = self._field(form, "action").strip().casefold()
        message = self._field(form, "message").strip()

        if action not in {"enable", "disable"}:
            self._send_json(
                {"error": "Choose whether to enable or disable maintenance."},
                400,
            )
            return

        if len(message) > MAX_MAINTENANCE_MESSAGE:
            self._send_json(
                {
                    "error": (
                        f"Keep the maintenance message under "
                        f"{MAX_MAINTENANCE_MESSAGE} characters."
                    )
                },
                400,
            )
            return

        enabled = action == "enable"

        if enabled and not message:
            message = DEFAULT_MAINTENANCE_MESSAGE

        try:
            state = save_maintenance_state(enabled, message)
        except sqlite3.Error as error:
            print("Maintenance save error:", error)
            self._send_json(
                {"error": "Could not save the maintenance setting."},
                500,
            )
            return

        log_maintenance_action(
            self._admin_actor_label(),
            "Maintenance enabled" if enabled else "Maintenance disabled",
            message if enabled else "",
        )

        self._send_json(
            {
                "success": True,
                "maintenance": state,
                "message": (
                    "Maintenance mode is on. Student and staff access is paused."
                    if enabled
                    else "Maintenance mode is off. The portal is open again."
                ),
            }
        )

    def _post_system_action(self, form):
        if not self._system_guard():
            return

        action = self._field(form, "action").strip().casefold()
        actor = self._admin_actor_label()

        if action == "integrity-check":
            try:
                with database_connection() as connection:
                    result = connection.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()[0]
            except sqlite3.Error as error:
                print("Integrity check error:", error)
                self._send_json(
                    {"error": "The integrity check could not run."},
                    500,
                )
                return

            passed = str(result or "").casefold() == "ok"

            log_maintenance_action(
                actor,
                "Database integrity check",
                "passed" if passed else str(result),
            )

            self._send_json(
                {
                    "success": True,
                    "message": (
                        "Database integrity check passed."
                        if passed
                        else f"Integrity check reported: {result}"
                    ),
                }
            )
            return

        if action == "compact-database":
            try:
                before = DATABASE_PATH.stat().st_size
            except OSError:
                before = 0

            try:
                # VACUUM cannot run inside a transaction.
                connection = sqlite3.connect(str(DATABASE_PATH), timeout=30)
                try:
                    connection.isolation_level = None
                    connection.execute("VACUUM")
                finally:
                    connection.close()
            except sqlite3.Error as error:
                print("Database compact error:", error)
                self._send_json(
                    {"error": "The database could not be compacted."},
                    500,
                )
                return

            try:
                after = DATABASE_PATH.stat().st_size
            except OSError:
                after = 0

            log_maintenance_action(
                actor,
                "Database compacted",
                f"{format_size(before)} \u2192 {format_size(after)}",
            )

            self._send_json(
                {
                    "success": True,
                    "message": (
                        "Database compacted: "
                        f"{format_size(before)} \u2192 {format_size(after)}."
                    ),
                }
            )
            return

        if action == "clear-sessions":
            valid_tokens = (
                set(SESSIONS)
                | set(WORKER_SESSIONS)
                | set(ADMIN_SESSIONS)
            )

            try:
                with database_connection() as connection:
                    stored = [
                        row[0]
                        for row in connection.execute(
                            "SELECT token FROM Portal_Sessions"
                        ).fetchall()
                    ]
                    stale = [
                        token for token in stored
                        if token not in valid_tokens
                    ]

                    if stale:
                        connection.executemany(
                            "DELETE FROM Portal_Sessions WHERE token = ?",
                            [(token,) for token in stale],
                        )
            except sqlite3.Error as error:
                print("Stale session cleanup error:", error)
                self._send_json(
                    {"error": "Stale sessions could not be cleared."},
                    500,
                )
                return

            log_maintenance_action(
                actor,
                "Stale sessions cleared",
                f"{len(stale)} removed",
            )

            self._send_json(
                {
                    "success": True,
                    "message": (
                        f"Cleared {len(stale)} stale session "
                        f"record{'s' if len(stale) != 1 else ''}."
                    ),
                }
            )
            return

        self._send_json({"error": "Unknown maintenance action."}, 400)

    # -----------------------------------------------------
    # REGULAR ADMIN DASHBOARD
    # -----------------------------------------------------

    def _show_admin(self):
        role = self._admin_role()

        if role != "admin":
            if role == "super_admin":
                self._redirect("/super-admin")
            else:
                self._redirect("/")
            return

        self._serve_html_file(ADMIN_DIR, "admin.html")

    # -----------------------------------------------------
    # SUPER ADMIN DASHBOARD
    # -----------------------------------------------------

    def _show_super_admin(self):
        role = self._admin_role()

        if role != "super_admin":
            if role == "admin":
                self._redirect("/admin")
            else:
                self._redirect("/")
            return

        self._serve_html_file(DEVELOPER_DIR, "super_admin.html")

    # -----------------------------------------------------
    # NORMAL USER DASHBOARD
    # -----------------------------------------------------

    def _show_landuser(self):
        token = self._cookie_value("portal_session")
        user_id = SESSIONS.get(token or "")

        if user_id is None:
            self._redirect("/")
            return

        try:
            with database_connection() as connection:
                user = connection.execute(
                    """
                    SELECT U_SID, U_Type, U_Status
                    FROM "User"
                    WHERE U_ID = ?
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("User dashboard database error:", error)
            self._redirect("/")
            return

        if user is None:
            SESSIONS.pop(token or "", None)
            self._redirect("/")
            return

        account_type = user[1].strip().casefold() if user[1] else ""
        status = user[2].strip().casefold() if user[2] else ""

        if account_type != "user" or status != "active":
            SESSIONS.pop(token or "", None)
            self._redirect("/")
            return

        self._serve_html_file(USER_DIR, "landuser.html")

    # -----------------------------------------------------
    # WORKER PAGE
    # -----------------------------------------------------

    def _show_worker(self):
        if not self._is_authenticated_worker():
            self._redirect("/")
            return

        self._serve_html_file(WORKER_DIR, "worker.html")

    # -----------------------------------------------------
    # CREATE REGULAR USER SESSION
    # -----------------------------------------------------

    def _issue_user_session(self, user_id):
        """Clear other sessions and create a fresh user session token."""

        old_user_token = self._cookie_value("portal_session")
        if old_user_token:
            SESSIONS.pop(old_user_token, None)
            _delete_session_from_db(old_user_token)

        old_worker_token = self._cookie_value("portal_worker")
        if old_worker_token:
            WORKER_SESSIONS.pop(old_worker_token, None)
            _delete_session_from_db(old_worker_token)

        old_admin_token = self._cookie_value("portal_admin")
        if old_admin_token:
            ADMIN_SESSIONS.pop(old_admin_token, None)
            ADMIN_ACCOUNTS.pop(old_admin_token, None)
            _delete_session_from_db(old_admin_token)

        token = secrets.token_urlsafe(32)
        SESSIONS[token] = user_id
        _save_session_to_db(token, "user", user_id)

        return token

    def _create_user_session(self, user_id):
        token = self._issue_user_session(user_id)

        self.send_response(303)
        self.send_header("Location", "/landuser")
        self.send_header(
            "Set-Cookie",
            f"portal_session={token}; Path=/; HttpOnly; SameSite=Lax",
        )
        self.send_header(
            "Set-Cookie",
            "portal_worker=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
        )
        self.send_header(
            "Set-Cookie",
            "portal_admin=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    # -----------------------------------------------------
    # CURRENT NORMAL USER (SESSION CHECK)
    # -----------------------------------------------------

    def _authenticated_user_id(self):
        """Return the U_ID of the logged-in active User, or None."""

        token = self._cookie_value("portal_session")
        user_id = SESSIONS.get(token or "")

        if user_id is None:
            return None

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT U_Type, U_Status
                    FROM "User"
                    WHERE U_ID = ?
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("User authentication database error:", error)
            return None

        if row is None:
            SESSIONS.pop(token or "", None)
            return None

        account_type = str(row[0] or "").strip().casefold()
        status = str(row[1] or "").strip().casefold()

        if account_type != "user" or status != "active":
            SESSIONS.pop(token or "", None)
            return None

        return user_id

    # -----------------------------------------------------
    # ADMIN SCHOLAR APPLICATION PAGE
    # -----------------------------------------------------

    def _show_admin_scholar(self):
        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._serve_html_file(
            SCHOLARSHIP_DIR,
            "Admin_Scholar.html",
        )

    # -----------------------------------------------------
    # MY ADMIN SCHOLAR APPLICATION (LATEST)
    # -----------------------------------------------------

    def _get_my_admin_scholar(self):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to view your application."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        SA_ID,
                        employee_id,
                        years_of_service,
                        dependent_relationship,
                        dependent_slot_number,
                        memo_reference,
                        employee_id_link,
                        status,
                        application_date
                    FROM Admin_Scholar
                    WHERE U_ID = ?
                    ORDER BY SA_ID DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Admin Scholar lookup database error:", error)
            self._send_json(
                {"error": "Could not load your application."},
                500,
            )
            return

        if row is None:
            self._send_json({"application": None})
            return

        self._send_json(
            {
                "application": {
                    "id": row[0],
                    "employee_id": row[1],
                    "years_of_service": row[2],
                    "dependent_relationship": row[3],
                    "dependent_slot_number": row[4],
                    "memo_reference": row[5],
                    "has_file": bool(row[6]),
                    "status": row[7] or "Pending",
                    "application_date": row[8],
                }
            }
        )

    # -----------------------------------------------------
    # SUBMIT ADMIN SCHOLAR APPLICATION
    # -----------------------------------------------------

    def _submit_admin_scholar(self, form):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to submit an application."},
                401,
            )
            return

        employee_id = normalize_school_id(
            self._field(form, "employee_id")
        )
        relationship = self._field(form, "dependent_relationship").strip()
        memo_reference = self._field(form, "memo_reference").strip()

        if not is_valid_school_id(employee_id):
            self._send_json({"error": SCHOOL_ID_ERROR}, 400)
            return

        if not is_dummy_worker_id(employee_id):
            self._send_json({"error": WORKER_ID_ERROR}, 400)
            return

        try:
            years = int(self._field(form, "years_of_service").strip())
        except ValueError:
            years = -1

        if years < 0 or years > MAX_YEARS_OF_SERVICE:
            self._send_json(
                {
                    "error": (
                        "Years of service must be a whole number "
                        f"from 0 to {MAX_YEARS_OF_SERVICE}."
                    )
                },
                400,
            )
            return

        if relationship not in ALLOWED_RELATIONSHIPS:
            self._send_json(
                {"error": "Select the dependent's relationship."},
                400,
            )
            return

        try:
            slot = int(self._field(form, "dependent_slot_number").strip())
        except ValueError:
            slot = 0

        if slot < 1 or slot > MAX_DEPENDENT_SLOT:
            self._send_json(
                {
                    "error": (
                        "Dependent slot number must be from 1 "
                        f"to {MAX_DEPENDENT_SLOT}."
                    )
                },
                400,
            )
            return

        if not MEMO_REFERENCE_PATTERN.fullmatch(memo_reference):
            self._send_json(
                {
                    "error": (
                        "Enter the memo reference (letters, numbers, "
                        "spaces, and . / _ # -)."
                    )
                },
                400,
            )
            return

        source = get_grantee_source("admin")
        incomplete = find_incomplete_application(user_id, source)
        existing_link = (
            incomplete.get("employee_id_link") if incomplete else None
        )

        # Decode and verify the uploaded employee ID file.
        try:
            id_file = base64.b64decode(
                self._field(form, "id_file"),
                validate=True,
            )
        except (binascii.Error, ValueError):
            id_file = b""

        if not id_file and not existing_link:
            self._send_json(
                {"error": "Attach the employee ID (JPG, PNG, or PDF)."},
                400,
            )
            return

        if id_file and len(id_file) > MAX_ID_FILE_BYTES:
            self._send_json(
                {"error": "The employee ID file must not exceed 2 MB."},
                400,
            )
            return

        if id_file:
            is_known_file_type = (
                id_file.startswith(b"\xff\xd8\xff")            # JPEG
                or id_file.startswith(b"\x89PNG\r\n\x1a\n")    # PNG
                or id_file.startswith(b"%PDF-")                # PDF
            )

            if not is_known_file_type:
                self._send_json(
                    {
                        "error": (
                            "The employee ID must be a JPG, PNG, or PDF "
                            "file."
                        )
                    },
                    400,
                )
                return

        try:
            with database_connection() as connection:
                # Serialize employee-cap checks so concurrent submissions
                # cannot both consume the same remaining slot.
                connection.execute("BEGIN IMMEDIATE")

                # Only one scholarship application at a time (any program).
                active_program = find_active_application(connection, user_id)

                if active_program:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active application "
                                f"for the {active_program}. You can only "
                                "apply for one scholarship at a time."
                            )
                        },
                        409,
                    )
                    return

                # One active (Pending/Eligible/Approved) application per user.
                own = connection.execute(
                    """
                    SELECT SA_ID
                    FROM Admin_Scholar
                    WHERE U_ID = ?
                      AND LOWER(COALESCE(status, 'pending'))
                          IN ('pending', 'eligible', 'approved')
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if own:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active Admin Scholar "
                                "application."
                            )
                        },
                        409,
                    )
                    return

                active_employee_applicants = connection.execute(
                    """
                    SELECT COUNT(DISTINCT U_ID)
                    FROM Admin_Scholar
                    WHERE UPPER(TRIM(employee_id)) = ?
                      AND LOWER(TRIM(COALESCE(status, 'pending')))
                          IN ('applied', 'pending', 'eligible', 'approved')
                    """,
                    (employee_id,),
                ).fetchone()[0]

                cap_reached = (
                    active_employee_applicants
                    >= MAX_ADMIN_SCHOLAR_APPLICANTS
                )

                if not cap_reached:
                    # A dependent slot of an employee can only be used once.
                    slot_taken = connection.execute(
                        """
                        SELECT SA_ID
                        FROM Admin_Scholar
                        WHERE UPPER(TRIM(employee_id)) = ?
                          AND dependent_slot_number = ?
                          AND LOWER(TRIM(COALESCE(status, 'pending')))
                              IN ('applied', 'pending', 'eligible', 'approved')
                        LIMIT 1
                        """,
                        (employee_id, slot),
                    ).fetchone()

                    if slot_taken:
                        self._send_json(
                            {
                                "error": (
                                    "That dependent slot is already used for "
                                    "this employee."
                                )
                            },
                            409,
                        )
                        return

                application_status = "Rejected" if cap_reached else "Pending"

                employee_id_link = (
                    save_application_file(id_file, "admin", "employee_id")
                    or existing_link
                )

                if incomplete:
                    cursor = connection.execute(
                        """
                        UPDATE Admin_Scholar SET
                            employee_id = ?,
                            years_of_service = ?,
                            dependent_relationship = ?,
                            dependent_slot_number = ?,
                            memo_reference = ?,
                            employee_id_link = ?,
                            status = ?
                        WHERE SA_ID = ?
                          AND U_ID = ?
                          AND LOWER(COALESCE(status, 'pending')) = 'incomplete'
                        """,
                        (
                            employee_id,
                            years,
                            relationship,
                            slot,
                            memo_reference,
                            employee_id_link,
                            application_status,
                            incomplete["id"],
                            user_id,
                        ),
                    )

                    if cursor.rowcount == 0:
                        self._send_json(
                            {
                                "error": (
                                    "This application can no longer be "
                                    "edited. Refresh the page and try again."
                                )
                            },
                            409,
                        )
                        return

                    application_id = incomplete["id"]
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO Admin_Scholar (
                            U_ID,
                            employee_id,
                            years_of_service,
                            dependent_relationship,
                            dependent_slot_number,
                            memo_reference,
                            employee_id_link,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            user_id,
                            employee_id,
                            years,
                            relationship,
                            slot,
                            memo_reference,
                            employee_id_link,
                            application_status,
                        ),
                    )

                    application_id = cursor.lastrowid

            if application_status == "Rejected":
                response_message = (
                    "The employee ID has reached the limit of "
                    f"{MAX_ADMIN_SCHOLAR_APPLICANTS} Admin Scholar applicants. "
                    "This application was automatically rejected."
                )
            elif incomplete:
                response_message = (
                    "Your updated application was resubmitted and is now "
                    "pending review."
                )
            else:
                response_message = (
                    "Your application was submitted and is now pending review."
                )

            self._send_json(
                {
                    "success": True,
                    "message": response_message,
                    "application": {
                        "id": application_id,
                        "status": application_status,
                    },
                },
                201,
            )

        except (sqlite3.Error, OSError) as error:
            print("Admin Scholar submit database error:", error)

            self._send_json(
                {"error": "Could not save your application."},
                500,
            )

    # -----------------------------------------------------
    # OTHER RELATIVES SUBMIT
    # -----------------------------------------------------

    def _submit_other_relatives(self, form):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to submit an application."},
                401,
            )
            return

        employee_id = normalize_school_id(
            self._field(form, "employee_id")
        )
        relationship = self._field(form, "relative_relationship").strip()

        if not is_valid_school_id(employee_id):
            self._send_json({"error": SCHOOL_ID_ERROR}, 400)
            return

        if not is_dummy_worker_id(employee_id):
            self._send_json({"error": WORKER_ID_ERROR}, 400)
            return

        try:
            years = int(self._field(form, "years_of_service").strip())
        except ValueError:
            years = -1

        if years < 0 or years > MAX_YEARS_OF_SERVICE:
            self._send_json(
                {
                    "error": (
                        "Years of service must be a whole number "
                        f"from 0 to {MAX_YEARS_OF_SERVICE}."
                    )
                },
                400,
            )
            return

        if relationship not in ALLOWED_OTHER_RELATIONSHIPS:
            self._send_json(
                {"error": "Select the relative's relationship to the employee."},
                400,
            )
            return

        source = get_grantee_source("relative")
        incomplete = find_incomplete_application(user_id, source)
        existing_link = (
            incomplete.get("employee_id_link") if incomplete else None
        )

        # Decode and verify the uploaded employee ID file.
        try:
            id_file = base64.b64decode(
                self._field(form, "id_file"),
                validate=True,
            )
        except (binascii.Error, ValueError):
            id_file = b""

        if not id_file and not existing_link:
            self._send_json(
                {"error": "Attach the employee ID (JPG, PNG, or PDF)."},
                400,
            )
            return

        if id_file and len(id_file) > MAX_ID_FILE_BYTES:
            self._send_json(
                {"error": "The employee ID file must not exceed 2 MB."},
                400,
            )
            return

        if id_file:
            is_known_file_type = (
                id_file.startswith(b"\xff\xd8\xff")            # JPEG
                or id_file.startswith(b"\x89PNG\r\n\x1a\n")    # PNG
                or id_file.startswith(b"%PDF-")                # PDF
            )

            if not is_known_file_type:
                self._send_json(
                    {
                        "error": (
                            "The employee ID must be a JPG, PNG, or PDF "
                            "file."
                        )
                    },
                    400,
                )
                return

        try:
            with database_connection() as connection:
                # Serialize employee-cap checks so concurrent submissions
                # cannot both consume the same remaining slot.
                connection.execute("BEGIN IMMEDIATE")

                # Only one scholarship application at a time (any program).
                active_program = find_active_application(connection, user_id)

                if active_program:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active application "
                                f"for the {active_program}. You can only "
                                "apply for one scholarship at a time."
                            )
                        },
                        409,
                    )
                    return

                # One active application per user for this program.
                own = connection.execute(
                    """
                    SELECT SO_ID
                    FROM Other_Relative
                    WHERE U_ID = ?
                      AND LOWER(COALESCE(status, 'pending'))
                          IN ('pending', 'eligible', 'approved')
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if own:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active Other Relatives "
                                "application."
                            )
                        },
                        409,
                    )
                    return

                active_employee_applicants = connection.execute(
                    """
                    SELECT COUNT(DISTINCT U_ID)
                    FROM Other_Relative
                    WHERE UPPER(TRIM(employee_id)) = ?
                      AND LOWER(TRIM(COALESCE(status, 'pending')))
                          IN ('applied', 'pending', 'eligible', 'approved')
                    """,
                    (employee_id,),
                ).fetchone()[0]
                cap_reached = (
                    active_employee_applicants
                    >= MAX_OTHER_RELATIVE_APPLICANTS
                )
                application_status = "Rejected" if cap_reached else "Pending"

                employee_id_link = (
                    save_application_file(id_file, "relative", "employee_id")
                    or existing_link
                )

                if incomplete:
                    cursor = connection.execute(
                        """
                        UPDATE Other_Relative SET
                            employee_id = ?,
                            years_of_service = ?,
                            relative_relationship = ?,
                            employee_id_link = ?,
                            status = ?
                        WHERE SO_ID = ?
                          AND U_ID = ?
                          AND LOWER(COALESCE(status, 'pending')) = 'incomplete'
                        """,
                        (
                            employee_id,
                            years,
                            relationship,
                            employee_id_link,
                            application_status,
                            incomplete["id"],
                            user_id,
                        ),
                    )

                    if cursor.rowcount == 0:
                        self._send_json(
                            {
                                "error": (
                                    "This application can no longer be "
                                    "edited. Refresh the page and try again."
                                )
                            },
                            409,
                        )
                        return

                    application_id = incomplete["id"]
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO Other_Relative (
                            U_ID,
                            employee_id,
                            years_of_service,
                            relative_relationship,
                            employee_id_link,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            user_id,
                            employee_id,
                            years,
                            relationship,
                            employee_id_link,
                            application_status,
                        ),
                    )

                    application_id = cursor.lastrowid

            if application_status == "Rejected":
                response_message = (
                    "The employee ID has reached the limit of "
                    f"{MAX_OTHER_RELATIVE_APPLICANTS} Other Relatives applicant. "
                    "This application was automatically rejected."
                )
            elif incomplete:
                response_message = (
                    "Your updated application was resubmitted and is now "
                    "pending review."
                )
            else:
                response_message = (
                    "Your application was submitted and is now pending review."
                )

            self._send_json(
                {
                    "success": True,
                    "message": response_message,
                    "application": {
                        "id": application_id,
                        "status": application_status,
                    },
                }
            )

        except (sqlite3.Error, OSError) as error:
            print("Other Relatives submit error:", error)
            self._send_json(
                {"error": "Could not save your application."},
                500,
            )

    # -----------------------------------------------------
    # OTHER RELATIVES APPLICATION PAGE
    # -----------------------------------------------------

    def _show_other_relatives(self):
        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._serve_html_file(
            SCHOLARSHIP_DIR,
            "Other_Relatives.html",
            "Other_Relatives_Scholar.html",
        )

    # -----------------------------------------------------
    # MY OTHER RELATIVES APPLICATION (LATEST)
    # -----------------------------------------------------

    def _get_my_other_relatives(self):
        """Return the latest Other Relatives application for the logged-in user."""

        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to view your application."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        SO_ID,
                        employee_id,
                        years_of_service,
                        relative_relationship,
                        employee_id_link,
                        status,
                        application_date
                    FROM Other_Relative
                    WHERE U_ID = ?
                    ORDER BY SO_ID DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

            if row is None:
                self._send_json({"application": None})
                return

            self._send_json(
                {
                    "application": {
                        "id": row[0],
                        "employee_id": row[1],
                        "years_of_service": row[2],
                        "relative_relationship": row[3],
                        "has_file": bool(row[4]),
                        "status": row[5] or "Pending",
                        "application_date": row[6],
                    }
                }
            )

        except sqlite3.Error as error:
            print("Other Relatives lookup error:", error)
            self._send_json(
                {"error": "Could not retrieve your application."},
                500,
            )

    # -----------------------------------------------------
    # SPORTS AND ATHLETICS APPLICATION PAGE
    # -----------------------------------------------------

    def _show_sports_scholar(self):
        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._serve_html_file(
            SCHOLARSHIP_DIR,
            "Sports&Athletics.html",
            "Sport&Ath_Scholar.html",
            "Sports_Athletics.html",
        )

    # -----------------------------------------------------
    # MY SPORTS AND ATHLETICS APPLICATION (LATEST)
    # -----------------------------------------------------

    def _get_my_sports_scholar(self):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to view your application."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        SS_ID,
                        sport_type,
                        competition_level,
                        is_active_varsity,
                        unexcused_absences_count,
                        term_average_grade,
                        certificate_link,
                        status,
                        application_date
                    FROM "Sport&Ath_Scholar"
                    WHERE U_ID = ?
                    ORDER BY SS_ID DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Sports scholar lookup database error:", error)
            self._send_json(
                {"error": "Could not load your application."},
                500,
            )
            return

        if row is None:
            self._send_json({"application": None})
            return

        self._send_json(
            {
                "application": {
                    "id": row[0],
                    "sport_type": row[1],
                    "competition_level": row[2],
                    "is_active_varsity": bool(row[3]),
                    "unexcused_absences_count": row[4],
                    "term_average_grade": row[5],
                    "has_file": bool(row[6]),
                    "status": row[7] or "Pending",
                    "application_date": row[8],
                }
            }
        )

    # -----------------------------------------------------
    # SUBMIT SPORTS AND ATHLETICS APPLICATION
    # -----------------------------------------------------

    def _submit_sports_scholar(self, form):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to submit an application."},
                401,
            )
            return

        sport_type = " ".join(
            self._field(form, "sport_type").split()
        )

        if not SPORT_TYPE_PATTERN.fullmatch(sport_type):
            self._send_json(
                {
                    "error": (
                        "Enter your sport (letters, spaces, and "
                        ". ' / & - only)."
                    )
                },
                400,
            )
            return

        level_key = " ".join(
            self._field(form, "competition_level").strip().lower().split()
        )
        competition_level = COMPETITION_LEVELS.get(level_key)

        if competition_level is None:
            self._send_json(
                {"error": "Select the competition level."},
                400,
            )
            return

        is_active_varsity = parse_checkbox(
            self._field(form, "is_active_varsity")
        )

        if is_active_varsity is None:
            self._send_json(
                {"error": "Invalid varsity membership value."},
                400,
            )
            return

        # Program requirement: must remain an active varsity member.
        if is_active_varsity != 1:
            self._send_json(
                {
                    "error": (
                        "Only active varsity members can apply for the "
                        "Sports and Athletics Scholarship."
                    )
                },
                400,
            )
            return

        try:
            absences = int(
                self._field(form, "unexcused_absences_count").strip()
            )
        except ValueError:
            absences = -1

        if absences < 0 or absences > MAX_UNEXCUSED_ABSENCES:
            self._send_json(
                {
                    "error": (
                        "Unexcused absences must be a whole number "
                        f"from 0 to {MAX_UNEXCUSED_ABSENCES}."
                    )
                },
                400,
            )
            return

        try:
            grade = round(
                float(self._field(form, "term_average_grade").strip()),
                2,
            )
        except ValueError:
            grade = 0.0

        if not (MIN_TERM_GRADE <= grade <= MAX_TERM_GRADE):
            self._send_json(
                {
                    "error": (
                        "Term average grade must be from "
                        f"{MIN_TERM_GRADE:.2f} to {MAX_TERM_GRADE:.2f}."
                    )
                },
                400,
            )
            return

        source = get_grantee_source("sports")
        incomplete = find_incomplete_application(user_id, source)
        existing_link = (
            incomplete.get("certificate_link") if incomplete else None
        )

        # The Sports page sends the file as "id_file".
        certificate, file_error = decode_upload(
            self._field(form, "certificate_file")
            or self._field(form, "id_file"),
            required=not existing_link,
        )

        if file_error:
            self._send_json({"error": file_error}, 400)
            return

        try:
            with database_connection() as connection:
                # Only one scholarship application at a time (any program).
                active_program = find_active_application(connection, user_id)

                if active_program:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active application "
                                f"for the {active_program}. You can only "
                                "apply for one scholarship at a time."
                            )
                        },
                        409,
                    )
                    return

                # One active (Pending/Eligible/Approved) application per user.
                existing = connection.execute(
                    """
                    SELECT SS_ID
                    FROM "Sport&Ath_Scholar"
                    WHERE U_ID = ?
                      AND LOWER(COALESCE(status, 'pending'))
                          IN ('pending', 'eligible', 'approved')
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if existing:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active Sports and "
                                "Athletics application."
                            )
                        },
                        409,
                    )
                    return

                certificate_link = (
                    save_application_file(
                        certificate,
                        "sports",
                        "certificate",
                    )
                    or existing_link
                )

                if incomplete:
                    cursor = connection.execute(
                        """
                        UPDATE "Sport&Ath_Scholar" SET
                            sport_type = ?,
                            competition_level = ?,
                            is_active_varsity = ?,
                            unexcused_absences_count = ?,
                            term_average_grade = ?,
                            certificate_link = ?,
                            status = 'Pending'
                        WHERE SS_ID = ?
                          AND U_ID = ?
                          AND LOWER(COALESCE(status, 'pending')) = 'incomplete'
                        """,
                        (
                            sport_type,
                            competition_level,
                            is_active_varsity,
                            absences,
                            grade,
                            certificate_link,
                            incomplete["id"],
                            user_id,
                        ),
                    )

                    if cursor.rowcount == 0:
                        self._send_json(
                            {
                                "error": (
                                    "This application can no longer be "
                                    "edited. Refresh the page and try again."
                                )
                            },
                            409,
                        )
                        return

                    application_id = incomplete["id"]
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO "Sport&Ath_Scholar" (
                            U_ID,
                            sport_type,
                            competition_level,
                            is_active_varsity,
                            unexcused_absences_count,
                            term_average_grade,
                            certificate_link,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending')
                        """,
                        (
                            user_id,
                            sport_type,
                            competition_level,
                            is_active_varsity,
                            absences,
                            grade,
                            certificate_link,
                        ),
                    )

                    application_id = cursor.lastrowid

            self._send_json(
                {
                    "success": True,
                    "message": (
                        "Your updated application was resubmitted and is "
                        "now pending review."
                        if incomplete
                        else "Your application was submitted and is now "
                        "pending review."
                    ),
                    "application": {
                        "id": application_id,
                        "status": "Pending",
                    },
                },
                201,
            )

        except (sqlite3.Error, OSError) as error:
            print("Sports scholar submit database error:", error)

            self._send_json(
                {"error": "Could not save your application."},
                500,
            )

    # -----------------------------------------------------
    # UNIFAST APPLICATION PAGE
    # -----------------------------------------------------

    def _show_unifast_scholar(self):
        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._serve_html_file(
            SCHOLARSHIP_DIR,
            "UniFast_Scholar.html",
            "UniFAST_Scholar.html",
            "UniFast.html",
        )

    # -----------------------------------------------------
    # MY UNIFAST APPLICATION (LATEST)
    # -----------------------------------------------------

    def _get_my_unifast_scholar(self):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to view your application."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        SU_ID,
                        qualifying_batch,
                        is_4ps_member,
                        monthly_household_income,
                        student_classification,
                        form_138_link,
                        good_moral_link,
                        birth_cert_link,
                        four_ps_id_link,
                        itr_link,
                        status,
                        application_date
                    FROM UniFast_Scholar
                    WHERE U_ID = ?
                    ORDER BY SU_ID DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("UniFAST lookup database error:", error)
            self._send_json(
                {"error": "Could not load your application."},
                500,
            )
            return

        if row is None:
            self._send_json({"application": None})
            return

        self._send_json(
            {
                "application": {
                    "id": row[0],
                    "qualifying_batch": row[1],
                    "is_4ps_member": bool(row[2]),
                    "monthly_household_income": row[3],
                    "student_classification": row[4],
                    "documents": {
                        "form_138": bool(row[5]),
                        "good_moral": bool(row[6]),
                        "birth_cert": bool(row[7]),
                        "four_ps_id": bool(row[8]),
                        "itr": bool(row[9]),
                    },
                    "status": row[10] or "Pending",
                    "application_date": row[11],
                }
            }
        )

    # -----------------------------------------------------
    # SUBMIT UNIFAST APPLICATION
    # -----------------------------------------------------

    def _submit_unifast_scholar(self, form):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to submit an application."},
                401,
            )
            return

        batch = " ".join(self._field(form, "qualifying_batch").split())

        if not QUALIFYING_BATCH_PATTERN.fullmatch(batch):
            self._send_json(
                {
                    "error": (
                        "Enter your qualifying batch (letters, numbers, "
                        "spaces, and . / -)."
                    )
                },
                400,
            )
            return

        class_key = " ".join(
            self._field(form, "student_classification").strip().lower().split()
        )
        classification = STUDENT_CLASSIFICATIONS.get(class_key)

        if classification is None:
            self._send_json(
                {"error": "Select your student classification."},
                400,
            )
            return

        member_value = self._field(form, "is_4ps_member").strip()
        is_4ps_member = parse_checkbox(member_value) if member_value else None

        if is_4ps_member is None:
            self._send_json(
                {"error": "Select whether you are a 4Ps member."},
                400,
            )
            return

        try:
            income = round(
                float(self._field(form, "monthly_household_income").strip()),
                2,
            )
        except ValueError:
            income = -1.0

        if (
            not math.isfinite(income)
            or income < 0
            or income > MAX_HOUSEHOLD_INCOME
        ):
            self._send_json(
                {
                    "error": (
                        "Monthly household income must be from 0 to "
                        f"{MAX_HOUSEHOLD_INCOME:,}."
                    )
                },
                400,
            )
            return

        # Form 138, good moral and birth certificate are always required.
        # Members must give the 4Ps ID; everyone else must give the ITR.
        # On an Incomplete resubmission, an uploaded document replaces the
        # stored one; a missing upload keeps the stored one.
        source = get_grantee_source("unifast")
        incomplete = find_incomplete_application(user_id, source)
        existing_links = incomplete or {}

        documents = {}

        for key, field, label in (
            ("form_138", "form_138_file", "Form 138 / report card"),
            (
                "good_moral",
                "good_moral_file",
                "Certificate of Good Moral Character",
            ),
            ("birth_cert", "birth_cert_file", "birth certificate"),
            ("four_ps_id", "four_ps_id_file", "4Ps ID"),
            ("itr", "itr_file", "ITR"),
        ):
            # A 4Ps ID is only kept for 4Ps members.
            if key == "four_ps_id" and not is_4ps_member:
                documents[key] = None
                continue

            data, file_error = decode_upload(
                self._field(form, field),
                label,
                required=(
                    (is_4ps_member != 1 if key == "itr" else True)
                    and not existing_links.get(f"{key}_link")
                ),
            )

            if file_error:
                self._send_json({"error": file_error}, 400)
                return

            documents[key] = data

        def link(key, document):
            return (
                save_application_file(documents[key], "unifast", document)
                or existing_links.get(f"{key}_link")
            )

        try:
            with database_connection() as connection:
                # Only one scholarship application at a time (any program).
                active_program = find_active_application(connection, user_id)

                if active_program:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active application "
                                f"for the {active_program}. You can only "
                                "apply for one scholarship at a time."
                            )
                        },
                        409,
                    )
                    return

                # One active (Pending/Eligible/Approved) application per user.
                existing = connection.execute(
                    """
                    SELECT SU_ID
                    FROM UniFast_Scholar
                    WHERE U_ID = ?
                      AND LOWER(COALESCE(status, 'pending'))
                          IN ('pending', 'eligible', 'approved')
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if existing:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active UniFAST "
                                "application."
                            )
                        },
                        409,
                    )
                    return

                form_138_link = link("form_138", "form_138")
                good_moral_link = link("good_moral", "good_moral")
                birth_cert_link = link("birth_cert", "birth_cert")
                four_ps_id_link = link("four_ps_id", "four_ps_id")
                itr_link = link("itr", "itr")

                if incomplete:
                    cursor = connection.execute(
                        """
                        UPDATE UniFast_Scholar SET
                            qualifying_batch = ?,
                            is_4ps_member = ?,
                            monthly_household_income = ?,
                            student_classification = ?,
                            form_138_link = ?,
                            good_moral_link = ?,
                            birth_cert_link = ?,
                            four_ps_id_link = ?,
                            itr_link = ?,
                            status = 'Pending'
                        WHERE SU_ID = ?
                          AND U_ID = ?
                          AND LOWER(COALESCE(status, 'pending')) = 'incomplete'
                        """,
                        (
                            batch,
                            is_4ps_member,
                            income,
                            classification,
                            form_138_link,
                            good_moral_link,
                            birth_cert_link,
                            four_ps_id_link,
                            itr_link,
                            incomplete["id"],
                            user_id,
                        ),
                    )

                    if cursor.rowcount == 0:
                        self._send_json(
                            {
                                "error": (
                                    "This application can no longer be "
                                    "edited. Refresh the page and try again."
                                )
                            },
                            409,
                        )
                        return

                    application_id = incomplete["id"]
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO UniFast_Scholar (
                            U_ID,
                            qualifying_batch,
                            is_4ps_member,
                            monthly_household_income,
                            student_classification,
                            form_138_link,
                            good_moral_link,
                            birth_cert_link,
                            four_ps_id_link,
                            itr_link,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending')
                        """,
                        (
                            user_id,
                            batch,
                            is_4ps_member,
                            income,
                            classification,
                            form_138_link,
                            good_moral_link,
                            birth_cert_link,
                            four_ps_id_link,
                            itr_link,
                        ),
                    )

                    application_id = cursor.lastrowid

            self._send_json(
                {
                    "success": True,
                    "message": (
                        "Your updated application was resubmitted and is "
                        "now pending review."
                        if incomplete
                        else "Your application was submitted and is now "
                        "pending review."
                    ),
                    "application": {
                        "id": application_id,
                        "status": "Pending",
                    },
                },
                201,
            )

        except (sqlite3.Error, OSError) as error:
            print("UniFAST submit database error:", error)

            self._send_json(
                {"error": "Could not save your application."},
                500,
            )

    # -----------------------------------------------------
    # WORKING SCHOLAR APPLICATION PAGE
    # -----------------------------------------------------

    def _show_working_scholar(self):
        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._serve_html_file(
            SCHOLARSHIP_DIR,
            "Working_Scholar.html",
            "Working_Scholar_Program.html",
            "WorkingScholar.html",
        )

    # -----------------------------------------------------
    # MY WORKING SCHOLAR APPLICATION (LATEST)
    # -----------------------------------------------------

    def _get_my_working_scholar(self):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to view your application."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        SW_ID,
                        general_weighted_average,
                        has_failing_grades,
                        assigned_office,
                        is_driver,
                        school_id_link,
                        drivers_license_link,
                        id_picture_link,
                        grades_link,
                        study_load_link,
                        status,
                        application_date
                    FROM Working_Scholar
                    WHERE U_ID = ?
                    ORDER BY SW_ID DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Working Scholar lookup database error:", error)
            self._send_json(
                {"error": "Could not load your application."},
                500,
            )
            return

        if row is None:
            self._send_json({"application": None})
            return

        self._send_json(
            {
                "application": {
                    "id": row[0],
                    "general_weighted_average": row[1],
                    "has_failing_grades": bool(row[2]),
                    "assigned_office": row[3],
                    "is_driver": bool(row[4]),
                    "documents": {
                        "school_id": bool(row[5]),
                        "drivers_license": bool(row[6]),
                        "id_picture": bool(row[7]),
                        "grades": bool(row[8]),
                        "study_load": bool(row[9]),
                    },
                    "status": row[10] or "Pending",
                    "application_date": row[11],
                }
            }
        )

    # -----------------------------------------------------
    # SUBMIT WORKING SCHOLAR APPLICATION
    # -----------------------------------------------------

    def _submit_working_scholar(self, form):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to submit an application."},
                401,
            )
            return

        try:
            gwa = round(
                float(self._field(form, "general_weighted_average").strip()),
                2,
            )
        except ValueError:
            gwa = 0.0

        # The chained comparison is False for NaN, so NaN is rejected too.
        if not (MIN_GWA <= gwa <= MAX_GWA):
            self._send_json(
                {
                    "error": (
                        "General weighted average must be from "
                        f"{MIN_GWA:.2f} to {MAX_GWA:.2f}."
                    )
                },
                400,
            )
            return

        failing_value = self._field(form, "has_failing_grades").strip()
        has_failing_grades = (
            parse_checkbox(failing_value) if failing_value else None
        )

        if has_failing_grades is None:
            self._send_json(
                {"error": "Select whether you have any failing grades."},
                400,
            )
            return

        driver_value = self._field(form, "is_driver").strip()
        is_driver = parse_checkbox(driver_value) if driver_value else None

        if is_driver is None:
            self._send_json(
                {"error": "Select whether you are a driver."},
                400,
            )
            return

        office = " ".join(self._field(form, "assigned_office").split())

        if not OFFICE_PATTERN.fullmatch(office):
            self._send_json(
                {
                    "error": (
                        "Enter the office (letters, numbers, and "
                        ". , & ' / ( ) - only)."
                    )
                },
                400,
            )
            return

        # School ID, ID photo, grades and study load are always required.
        # The driver's license is required only for drivers.
        # On an Incomplete resubmission, a missing upload keeps the
        # previously stored document.
        source = get_grantee_source("working")
        incomplete = find_incomplete_application(user_id, source)
        existing_links = incomplete or {}

        documents = {}

        for key, field, label in (
            ("school_id", "school_id_file", "school ID"),
            ("id_picture", "id_photo_file", "recent ID photograph"),
            (
                "grades",
                "grades_file",
                "previous grades or report card",
            ),
            ("study_load", "study_load_file", "study load"),
            (
                "drivers_license",
                "drivers_license_file",
                "driver's license",
            ),
        ):
            # A license is only kept for drivers.
            if key == "drivers_license" and not is_driver:
                documents[key] = None
                continue

            data, file_error = decode_upload(
                self._field(form, field),
                label,
                required=not existing_links.get(f"{key}_link"),
            )

            if file_error:
                self._send_json({"error": file_error}, 400)
                return

            documents[key] = data

        def link(key, document):
            return (
                save_application_file(documents[key], "working", document)
                or existing_links.get(f"{key}_link")
            )

        try:
            with database_connection() as connection:
                # Only one scholarship application at a time (any program).
                active_program = find_active_application(connection, user_id)

                if active_program:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active application "
                                f"for the {active_program}. You can only "
                                "apply for one scholarship at a time."
                            )
                        },
                        409,
                    )
                    return

                # One active (Pending/Eligible/Approved) application per user.
                existing = connection.execute(
                    """
                    SELECT SW_ID
                    FROM Working_Scholar
                    WHERE U_ID = ?
                      AND LOWER(COALESCE(status, 'pending'))
                          IN ('pending', 'eligible', 'approved')
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if existing:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active Working "
                                "Scholar application."
                            )
                        },
                        409,
                    )
                    return

                school_id_link = link("school_id", "school_id")
                drivers_license_link = link(
                    "drivers_license",
                    "drivers_license",
                )
                id_picture_link = link("id_picture", "id_picture")
                grades_link = link("grades", "grades")
                study_load_link = link("study_load", "study_load")

                if incomplete:
                    cursor = connection.execute(
                        """
                        UPDATE Working_Scholar SET
                            general_weighted_average = ?,
                            has_failing_grades = ?,
                            assigned_office = ?,
                            is_driver = ?,
                            school_id_link = ?,
                            drivers_license_link = ?,
                            id_picture_link = ?,
                            grades_link = ?,
                            study_load_link = ?,
                            status = 'Pending'
                        WHERE SW_ID = ?
                          AND U_ID = ?
                          AND LOWER(COALESCE(status, 'pending')) = 'incomplete'
                        """,
                        (
                            gwa,
                            has_failing_grades,
                            office,
                            is_driver,
                            school_id_link,
                            drivers_license_link,
                            id_picture_link,
                            grades_link,
                            study_load_link,
                            incomplete["id"],
                            user_id,
                        ),
                    )

                    if cursor.rowcount == 0:
                        self._send_json(
                            {
                                "error": (
                                    "This application can no longer be "
                                    "edited. Refresh the page and try again."
                                )
                            },
                            409,
                        )
                        return

                    application_id = incomplete["id"]
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO Working_Scholar (
                            U_ID,
                            general_weighted_average,
                            has_failing_grades,
                            assigned_office,
                            is_driver,
                            school_id_link,
                            drivers_license_link,
                            id_picture_link,
                            grades_link,
                            study_load_link,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending')
                        """,
                        (
                            user_id,
                            gwa,
                            has_failing_grades,
                            office,
                            is_driver,
                            school_id_link,
                            drivers_license_link,
                            id_picture_link,
                            grades_link,
                            study_load_link,
                        ),
                    )

                    application_id = cursor.lastrowid

            self._send_json(
                {
                    "success": True,
                    "message": (
                        "Your updated application was resubmitted and is "
                        "now pending review."
                        if incomplete
                        else "Your application was submitted and is now "
                        "pending review."
                    ),
                    "application": {
                        "id": application_id,
                        "status": "Pending",
                    },
                },
                201,
            )

        except (sqlite3.Error, OSError) as error:
            print("Working Scholar submit database error:", error)

            self._send_json(
                {"error": "Could not save your application."},
                500,
            )

    # -----------------------------------------------------
    # ACADEMIC SCHOLARSHIP APPLICATION PAGE
    # -----------------------------------------------------

    def _show_academic_scholar(self):
        if self._authenticated_user_id() is None:
            self._redirect("/")
            return

        self._serve_html_file(
            SCHOLARSHIP_DIR,
            "Academic_Scholarship.html",
            "Academic_Scholar.html",
            "AcademicScholarship.html",
        )

    # -----------------------------------------------------
    # MY ACADEMIC SCHOLARSHIP APPLICATION (LATEST)
    # -----------------------------------------------------

    def _get_my_academic_scholar(self):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to view your application."},
                401,
            )
            return

        try:
            with database_connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        SAA_ID,
                        current_term_gwa,
                        lowest_subject_grade,
                        enrolled_units,
                        renewal_term,
                        grades_link,
                        status,
                        application_date
                    FROM Academic_Scholar
                    WHERE U_ID = ?
                    ORDER BY SAA_ID DESC
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

        except sqlite3.Error as error:
            print("Academic Scholar lookup database error:", error)
            self._send_json(
                {"error": "Could not load your application."},
                500,
            )
            return

        if row is None:
            self._send_json({"application": None})
            return

        self._send_json(
            {
                "application": {
                    "id": row[0],
                    "current_term_gwa": row[1],
                    "lowest_subject_grade": row[2],
                    "enrolled_units": row[3],
                    "renewal_term": row[4],
                    "has_file": bool(row[5]),
                    "status": row[6] or "Pending",
                    "application_date": row[7],
                }
            }
        )

    # -----------------------------------------------------
    # SUBMIT ACADEMIC SCHOLARSHIP APPLICATION
    # -----------------------------------------------------

    def _submit_academic_scholar(self, form):
        user_id = self._authenticated_user_id()

        if user_id is None:
            self._send_json(
                {"error": "Please log in to submit an application."},
                401,
            )
            return

        # Current term GWA (the program covers 1.00 to 1.80).
        try:
            gwa = round(
                float(self._field(form, "current_term_gwa").strip()),
                2,
            )
        except ValueError:
            gwa = 0.0

        # The chained comparison is False for NaN, so NaN is rejected too.
        if not (1.0 <= gwa <= MAX_PROGRAM_GWA):
            self._send_json(
                {
                    "error": (
                        "The Academic Scholarship covers a GWA of "
                        f"1.00 to {MAX_PROGRAM_GWA:.2f}."
                    )
                },
                400,
            )
            return

        # Lowest subject grade (1.00 to 5.00, not better than the GWA).
        try:
            lowest = round(
                float(self._field(form, "lowest_subject_grade").strip()),
                2,
            )
        except ValueError:
            lowest = 0.0

        if not (1.0 <= lowest <= 5.0) or lowest < gwa:
            self._send_json(
                {
                    "error": (
                        "Lowest subject grade must be from 1.00 to "
                        "5.00 and not better than your GWA."
                    )
                },
                400,
            )
            return

        # Enrolled units (whole number).
        try:
            units = int(self._field(form, "enrolled_units").strip())
        except ValueError:
            units = 0

        if units < 1 or units > MAX_ENROLLED_UNITS:
            self._send_json(
                {
                    "error": (
                        "Enrolled units must be a whole number from 1 "
                        f"to {MAX_ENROLLED_UNITS}."
                    )
                },
                400,
            )
            return

        # Term + school year, for example "1st Semester 2026-2027".
        renewal_term = " ".join(
            self._field(form, "renewal_term").split()
        )
        term_match = RENEWAL_TERM_PATTERN.fullmatch(renewal_term)

        if (
            term_match is None
            or int(term_match.group(3)) != int(term_match.group(2)) + 1
        ):
            self._send_json(
                {
                    "error": (
                        "Select the term and enter the school year "
                        "as two consecutive years, like 2026-2027."
                    )
                },
                400,
            )
            return

        source = get_grantee_source("academic")
        incomplete = find_incomplete_application(user_id, source)
        existing_link = (
            incomplete.get("grades_link") if incomplete else None
        )

        # Grades / report card file.
        grades, file_error = decode_upload(
            self._field(form, "grades_file"),
            "grades or report card",
            required=not existing_link,
        )

        if file_error:
            self._send_json({"error": file_error}, 400)
            return

        try:
            with database_connection() as connection:
                # Only one scholarship application at a time (any program).
                active_program = find_active_application(connection, user_id)

                if active_program:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active application "
                                f"for the {active_program}. You can only "
                                "apply for one scholarship at a time."
                            )
                        },
                        409,
                    )
                    return

                # One active (Pending/Eligible/Approved) application per user.
                existing = connection.execute(
                    """
                    SELECT SAA_ID
                    FROM Academic_Scholar
                    WHERE U_ID = ?
                      AND LOWER(COALESCE(status, 'pending'))
                          IN ('pending', 'eligible', 'approved')
                    LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if existing:
                    self._send_json(
                        {
                            "error": (
                                "You already have an active Academic "
                                "Scholarship application."
                            )
                        },
                        409,
                    )
                    return

                grades_link = (
                    save_application_file(
                        grades,
                        "academic",
                        "grades",
                    )
                    or existing_link
                )

                if incomplete:
                    cursor = connection.execute(
                        """
                        UPDATE Academic_Scholar SET
                            current_term_gwa = ?,
                            lowest_subject_grade = ?,
                            enrolled_units = ?,
                            renewal_term = ?,
                            grades_link = ?,
                            status = 'Pending'
                        WHERE SAA_ID = ?
                          AND U_ID = ?
                          AND LOWER(COALESCE(status, 'pending')) = 'incomplete'
                        """,
                        (
                            gwa,
                            lowest,
                            units,
                            renewal_term,
                            grades_link,
                            incomplete["id"],
                            user_id,
                        ),
                    )

                    if cursor.rowcount == 0:
                        self._send_json(
                            {
                                "error": (
                                    "This application can no longer be "
                                    "edited. Refresh the page and try again."
                                )
                            },
                            409,
                        )
                        return

                    application_id = incomplete["id"]
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO Academic_Scholar (
                            U_ID,
                            current_term_gwa,
                            lowest_subject_grade,
                            enrolled_units,
                            renewal_term,
                            grades_link,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?, 'Pending')
                        """,
                        (
                            user_id,
                            gwa,
                            lowest,
                            units,
                            renewal_term,
                            grades_link,
                        ),
                    )

                    application_id = cursor.lastrowid

            self._send_json(
                {
                    "success": True,
                    "message": (
                        "Your updated application was resubmitted and is "
                        "now pending review."
                        if incomplete
                        else "Your application was submitted and is now "
                        "pending review."
                    ),
                    "application": {
                        "id": application_id,
                        "status": "Pending",
                    },
                },
                201,
            )

        except (sqlite3.Error, OSError) as error:
            print("Academic Scholar submit database error:", error)

            self._send_json(
                {"error": "Could not save your application."},
                500,
            )

    # -----------------------------------------------------
    # STUDENT LOGOUT
    # -----------------------------------------------------

    def _logout(self):
        token = self._cookie_value("portal_session")

        if token:
            SESSIONS.pop(token, None)
            _delete_session_from_db(token)

        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header(
            "Set-Cookie",
            "portal_session=; Path=/; HttpOnly; "
            "SameSite=Lax; Max-Age=0",
        )
        self.end_headers()

    # -----------------------------------------------------
    # ADMIN LOGOUT
    # -----------------------------------------------------

    def _admin_logout(self):
        token = self._cookie_value("portal_admin")

        if token:
            ADMIN_SESSIONS.pop(token, None)
            ADMIN_ACCOUNTS.pop(token, None)
            _delete_session_from_db(token)

        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header(
            "Set-Cookie",
            "portal_admin=; Path=/; HttpOnly; "
            "SameSite=Lax; Max-Age=0",
        )
        self.end_headers()

    # -----------------------------------------------------
    # WORKER LOGOUT
    # -----------------------------------------------------

    def _worker_logout(self):
        token = self._cookie_value("portal_worker")

        if token:
            WORKER_SESSIONS.pop(token, None)
            _delete_session_from_db(token)

        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header(
            "Set-Cookie",
            "portal_worker=; Path=/; HttpOnly; "
            "SameSite=Lax; Max-Age=0",
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    # -----------------------------------------------------
    # SERVER LOGGING
    # -----------------------------------------------------

    def log_message(self, format, *args):
        print(f"{self.address_string()} - {format % args}")


# =========================================================
# START SERVER
# =========================================================

if __name__ == "__main__":
    print("=" * 60)
    print("St. Cecilia's College Portal")
    print("Application directory:", APP_DIR)
    print("Project root:", PROJECT_ROOT)
    print("HTML directory:", HTML_DIR)
    print("Login page:", LOGIN_DIR / "index.html")
    print("Registration page:", LOGIN_DIR / "register.html")
    print("Admin page:", ADMIN_DIR / "admin.html")
    print("Super Admin page:", DEVELOPER_DIR / "super_admin.html")
    print("Normal User page:", USER_DIR / "landuser.html")
    print("Worker page:", WORKER_DIR / "worker.html")
    print("Database:", DATABASE_PATH)
    print("=" * 60)

    initialize_database()

    if ai_api_key():
        print("AI student guide: enabled (Gemini model:", AI_MODEL + ")")
    else:
        print("AI student guide: disabled (set GEMINI_API_KEY to enable)")

    # Show where each scholarship page was found (or that it is missing).
    for label, names in (
        ("Admin Scholar page", ("Admin_Scholar.html",)),
        ("Other Relatives page", ("Other_Relatives.html",)),
        ("Sports page", ("Sports&Athletics.html", "Sport&Ath_Scholar.html")),
        ("UniFAST page", ("UniFast_Scholar.html",)),
        ("Working Scholar page", ("Working_Scholar.html",)),
        ("Academic Scholarship page", ("Academic_Scholarship.html",)),
    ):
        print(f"{label}:", find_page(SCHOLARSHIP_DIR, *names) or "NOT FOUND")

    server = ThreadingHTTPServer((HOST, PORT), PortalHandler)

    print(f"Portal URL: http://{HOST}:{PORT}/")

    try:
        server.serve_forever()

    except KeyboardInterrupt:
        print("\nShutting down the portal server...")

    finally:
        server.server_close()
