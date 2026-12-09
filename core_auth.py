"""Authentication, registration and session handling."""
from __future__ import annotations

import random
from datetime import timedelta

import streamlit as st

import core_config as config
import core_db as db
from core_comms import audit, notify
from core_security import hash_password, password_issues, valid_email, valid_phone, verify_password
from core_timeutil import now, parse, stamp, to_db

AVATAR_COLORS = ["#0D9488", "#4F46E5", "#DB2777", "#EA580C", "#0284C7", "#7C3AED", "#059669", "#DC2626"]


def get_user(user_id: int) -> dict | None:
    return db.query_one("SELECT * FROM users WHERE id=?", (user_id,))


def current_user() -> dict | None:
    uid = st.session_state.get("user_id")
    if not uid:
        return None
    user = get_user(uid)
    if not user or not user["is_active"]:
        st.session_state.pop("user_id", None)
        return None
    return user


def login(email: str, password: str) -> tuple[bool, str]:
    email = email.strip().lower()
    user = db.query_one("SELECT * FROM users WHERE email=?", (email,))
    if not user:
        return False, "No account found with that email."
    locked = parse(user["locked_until"])
    if locked and locked > now():
        mins = int((locked - now()).total_seconds() // 60) + 1
        return False, f"Too many failed attempts. Try again in {mins} min."
    if not verify_password(password, user["password_hash"]):
        failed = user["failed_logins"] + 1
        lock = None
        if failed >= config.MAX_FAILED_LOGINS:
            lock = to_db(now() + timedelta(minutes=config.LOCKOUT_MINUTES))
            failed = 0
        db.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (failed, lock, user["id"]))
        audit(user["id"], "login_failed", email)
        if lock:
            return False, f"Account locked for {config.LOCKOUT_MINUTES} minutes after repeated failures."
        left = config.MAX_FAILED_LOGINS - failed
        return False, f"Incorrect password. {left} attempt(s) left before a temporary lock."
    if not user["is_active"]:
        return False, "This account has been deactivated. Contact support."
    db.execute(
        "UPDATE users SET failed_logins=0, locked_until=NULL, last_login=? WHERE id=?",
        (stamp(), user["id"]),
    )
    audit(user["id"], "login", user["role"])
    st.session_state["user_id"] = user["id"]
    return True, f"Welcome back, {user['full_name'].split()[0]}!"


def logout() -> None:
    uid = st.session_state.get("user_id")
    if uid:
        audit(uid, "logout")
    for key in list(st.session_state.keys()):
        del st.session_state[key]


def register(
    role: str,
    full_name: str,
    email: str,
    password: str,
    phone: str = "",
    gender: str | None = None,
    dob: str | None = None,
    city: str = "",
    doctor: dict | None = None,
) -> tuple[bool, str]:
    full_name, email = full_name.strip(), email.strip().lower()
    if role not in ("patient", "doctor"):
        return False, "Invalid role."
    if len(full_name) < 3:
        return False, "Please enter your full name."
    if not valid_email(email):
        return False, "Please enter a valid email address."
    if not valid_phone(phone):
        return False, "Please enter a valid phone number."
    issues = password_issues(password)
    if issues:
        return False, "Password needs " + ", ".join(issues) + "."
    if db.query_one("SELECT id FROM users WHERE email=?", (email,)):
        return False, "An account with this email already exists."
    if role == "doctor":
        doctor = doctor or {}
        if not doctor.get("license_no"):
            return False, "Medical registration / licence number is required for doctors."
        if doctor.get("specialty") not in config.SPECIALTIES:
            return False, "Please choose a specialty."

    uid = db.execute(
        """INSERT INTO users (role, full_name, email, phone, password_hash, gender, dob, city,
                              avatar_color, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (role, full_name, email, phone.strip(), hash_password(password), gender, dob, city.strip(),
         random.choice(AVATAR_COLORS), stamp()),
    )
    if role == "patient":
        db.execute("INSERT INTO patient_profiles (user_id, blood_group) VALUES (?, 'Unknown')", (uid,))
        notify(uid, f"Welcome to {config.APP_NAME}!", "Complete your health profile to get better care.", "success")
    else:
        d = doctor or {}
        db.execute(
            """INSERT INTO doctor_profiles (user_id, specialty, qualification, experience_years, fee,
                                            languages, license_no, hospital, bio, is_verified)
               VALUES (?,?,?,?,?,?,?,?,?,0)""",
            (uid, d.get("specialty"), d.get("qualification", ""), int(d.get("experience_years") or 0),
             float(d.get("fee") or 500), d.get("languages", "English"), d.get("license_no"),
             d.get("hospital", ""), d.get("bio", "")),
        )
        # sensible default schedule: Mon–Sat 10:00–13:00 and 17:00–20:00
        rows = []
        for wd in range(6):
            rows.append((uid, wd, "10:00", "13:00", 30))
            rows.append((uid, wd, "17:00", "20:00", 30))
        db.executemany(
            "INSERT INTO availability (doctor_id, weekday, start_time, end_time, slot_minutes) VALUES (?,?,?,?,?)",
            rows,
        )
        notify(uid, "Verification pending", "An administrator will verify your licence shortly.", "warning")
        for admin in db.query("SELECT id FROM users WHERE role='admin'"):
            notify(admin["id"], "New doctor awaiting verification", f"{full_name} · {d.get('specialty')}", "warning")
    audit(uid, "register", role)
    return True, "Account created. You can sign in now."


def change_password(user_id: int, current: str, new: str) -> tuple[bool, str]:
    user = get_user(user_id)
    if not user or not verify_password(current, user["password_hash"]):
        return False, "Current password is incorrect."
    issues = password_issues(new)
    if issues:
        return False, "New password needs " + ", ".join(issues) + "."
    db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new), user_id))
    audit(user_id, "password_changed")
    return True, "Password updated."
