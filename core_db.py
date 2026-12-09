"""SQLite persistence layer: schema, connection handling and small query helpers."""
from __future__ import annotations

import contextlib
import sqlite3
from typing import Any, Iterable, Iterator

import pandas as pd

import core_config as config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    role            TEXT NOT NULL CHECK (role IN ('patient','doctor','admin')),
    full_name       TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone           TEXT,
    password_hash   TEXT NOT NULL,
    gender          TEXT,
    dob             TEXT,
    city            TEXT,
    avatar_color    TEXT DEFAULT '#0D9488',
    is_active       INTEGER NOT NULL DEFAULT 1,
    failed_logins   INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_login      TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patient_profiles (
    user_id             INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    blood_group         TEXT,
    height_cm           REAL,
    weight_kg           REAL,
    allergies           TEXT,
    chronic_conditions  TEXT,
    current_medications TEXT,
    emergency_contact   TEXT
);

CREATE TABLE IF NOT EXISTS doctor_profiles (
    user_id          INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    specialty        TEXT NOT NULL,
    qualification    TEXT,
    experience_years INTEGER DEFAULT 0,
    fee              REAL NOT NULL DEFAULT 500,
    languages        TEXT,
    bio              TEXT,
    license_no       TEXT,
    hospital         TEXT,
    rating           REAL DEFAULT 0,
    reviews_count    INTEGER DEFAULT 0,
    is_verified      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS availability (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    weekday      INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    start_time   TEXT NOT NULL,
    end_time     TEXT NOT NULL,
    slot_minutes INTEGER NOT NULL DEFAULT 30
);

CREATE TABLE IF NOT EXISTS appointments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doctor_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scheduled_at   TEXT NOT NULL,
    duration       INTEGER NOT NULL DEFAULT 30,
    mode           TEXT NOT NULL DEFAULT 'video',
    reason         TEXT,
    status         TEXT NOT NULL DEFAULT 'confirmed'
                   CHECK (status IN ('pending','confirmed','completed','cancelled','no_show')),
    room_id        TEXT,
    fee            REAL NOT NULL DEFAULT 0,
    payment_status TEXT NOT NULL DEFAULT 'paid',
    cancel_reason  TEXT,
    cancelled_by   TEXT,
    created_at     TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_active_slot
    ON appointments(doctor_id, scheduled_at) WHERE status IN ('pending','confirmed');
CREATE INDEX IF NOT EXISTS ix_appt_patient ON appointments(patient_id, scheduled_at);
CREATE INDEX IF NOT EXISTS ix_appt_doctor ON appointments(doctor_id, scheduled_at);

CREATE TABLE IF NOT EXISTS consultations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id  INTEGER NOT NULL UNIQUE REFERENCES appointments(id) ON DELETE CASCADE,
    subjective      TEXT,
    objective       TEXT,
    assessment      TEXT,
    plan            TEXT,
    diagnosis       TEXT,
    follow_up_date  TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prescriptions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id  INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
    patient_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doctor_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    diagnosis       TEXT,
    advice          TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prescription_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    prescription_id INTEGER NOT NULL REFERENCES prescriptions(id) ON DELETE CASCADE,
    medicine        TEXT NOT NULL,
    dosage          TEXT,
    frequency       TEXT,
    duration        TEXT,
    instructions    TEXT
);

CREATE TABLE IF NOT EXISTS vitals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recorded_at TEXT NOT NULL,
    systolic    INTEGER,
    diastolic   INTEGER,
    heart_rate  INTEGER,
    glucose     REAL,
    spo2        INTEGER,
    temperature REAL,
    weight      REAL,
    notes       TEXT
);
CREATE INDEX IF NOT EXISTS ix_vitals_patient ON vitals(patient_id, recorded_at);

CREATE TABLE IF NOT EXISTS records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    category    TEXT,
    filename    TEXT,
    mime        TEXT,
    size_bytes  INTEGER,
    data        BLOB,
    notes       TEXT,
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    receiver_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    is_read     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_pair ON messages(sender_id, receiver_id, created_at);

CREATE TABLE IF NOT EXISTS reviews (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id INTEGER NOT NULL UNIQUE REFERENCES appointments(id) ON DELETE CASCADE,
    patient_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doctor_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rating         INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment        TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no     TEXT NOT NULL UNIQUE,
    appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
    patient_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doctor_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    consult_fee    REAL NOT NULL,
    platform_fee   REAL NOT NULL,
    tax            REAL NOT NULL,
    total          REAL NOT NULL,
    method         TEXT,
    status         TEXT NOT NULL DEFAULT 'paid' CHECK (status IN ('paid','refunded','pending')),
    txn_ref        TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    body       TEXT,
    kind       TEXT DEFAULT 'info',
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    action     TEXT NOT NULL,
    details    TEXT,
    created_at TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextlib.contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]


def query_one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None


def scalar(sql: str, params: Iterable[Any] = (), default: Any = 0) -> Any:
    with get_conn() as conn:
        row = conn.execute(sql, tuple(params)).fetchone()
        if row is None or row[0] is None:
            return default
        return row[0]


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    """Run a write statement and return lastrowid."""
    with get_conn() as conn:
        cur = conn.execute(sql, tuple(params))
        return int(cur.lastrowid or 0)


def executemany(sql: str, rows: Iterable[Iterable[Any]]) -> None:
    with get_conn() as conn:
        conn.executemany(sql, [tuple(r) for r in rows])


def frame(sql: str, params: Iterable[Any] = ()) -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql_query(sql, conn, params=tuple(params))


def init_db() -> None:
    """Create tables; load demo data (demo mode) or lock demo accounts (live mode); create the admin from Secrets."""
    from core_seed import disable_demo_accounts, ensure_admin, seed_demo

    with get_conn() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
    if config.DEMO_MODE:
        if scalar("SELECT COUNT(*) FROM users") == 0:
            seed_demo()
    else:
        disable_demo_accounts()
    ensure_admin()
