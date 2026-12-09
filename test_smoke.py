"""Smoke tests: every page renders for its role without raising, and core flows work.

Run with:  pytest -q
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("TELEMED_DB_PATH", str(Path(tempfile.mkdtemp()) / "test.db"))

import pytest  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import core_appointments as appointments  # noqa: E402
import core_auth as auth  # noqa: E402
import core_clinical as clinical  # noqa: E402
import core_db as db  # noqa: E402
import core_pdf as pdf  # noqa: E402
import core_triage as triage  # noqa: E402
import core_users as users  # noqa: E402
from core_timeutil import now  # noqa: E402

db.init_db()

PAGES = {
    "patient": [
        ("page_patient_dashboard", "render"), ("page_patient_find_doctor", "render"),
        ("page_patient_appointments", "render"), ("page_common_video", "render"),
        ("page_patient_symptom_checker", "render"), ("page_patient_vitals", "render"),
        ("page_patient_records", "render"), ("page_patient_prescriptions", "render"),
        ("page_patient_billing", "render"), ("page_common_messages", "render"),
        ("page_common_notifications", "render"), ("page_common_profile", "render"),
    ],
    "doctor": [
        ("page_doctor_dashboard", "render"), ("page_doctor_appointments", "render"),
        ("page_doctor_consult", "render"), ("page_common_video", "render"),
        ("page_doctor_patients", "render"), ("page_doctor_schedule", "render"),
        ("page_common_messages", "render"), ("page_common_profile", "render"),
    ],
    "admin": [
        ("page_admin_dashboard", "render"), ("page_admin_management", "users_page"),
        ("page_admin_management", "verification_page"), ("page_admin_management", "appointments_page"),
        ("page_admin_management", "audit_page"), ("page_common_notifications", "render"),
        ("page_common_profile", "render"),
    ],
}

EMAILS = {"patient": "patient@caresphere.demo", "doctor": "doctor@caresphere.demo", "admin": "admin@caresphere.demo"}


def _uid(role: str) -> int:
    return db.query_one("SELECT id FROM users WHERE email=?", (EMAILS[role],))["id"]


def _page_script(module: str, func: str, uid: int) -> str:
    return f"""
import sys
sys.path.insert(0, {str(ROOT)!r})
import streamlit as st
import core_ui as ui
st.session_state["user_id"] = {uid}
ui.inject_css()
import importlib
importlib.import_module({module!r}).{func}()
"""


@pytest.mark.parametrize("role,module,func", [(r, m, f) for r, pages in PAGES.items() for m, f in pages])
def test_page_renders(role, module, func):
    at = AppTest.from_string(_page_script(module, func, _uid(role)), default_timeout=60).run()
    assert not at.exception, f"{module}.{func} raised: {at.exception}"


def test_full_app_login_screen():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception
    assert any("Welcome" in m.value for m in at.markdown)


@pytest.mark.parametrize("role", ["patient", "doctor", "admin"])
def test_full_app_logged_in(role):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.session_state["user_id"] = _uid(role)
    at.run()
    assert not at.exception


def test_login_and_lockout():
    ok, msg = auth.login("nobody@example.com", "whatever")
    assert not ok and "No account" in msg
    from core_security import hash_password, verify_password

    h = hash_password("Secret@123", 1000)
    assert verify_password("Secret@123", h)
    assert not verify_password("wrong", h)


def test_booking_flow():
    pid, did = _uid("patient"), db.query_one("SELECT user_id FROM doctor_profiles WHERE specialty='Neurologist'")["user_id"]
    slot = appointments.next_available(did, 14)
    assert slot is not None
    ok, msg, appt_id = appointments.book(pid, did, slot, "video", "Headache", "UPI")
    assert ok, msg
    ok2, _, _ = appointments.book(pid, did, slot, "video", "Again", "UPI")
    assert not ok2  # double booking blocked
    assert slot not in appointments.available_slots(did, slot.date())
    ok, msg = appointments.reschedule(appt_id, {"id": pid, "role": "patient"},
                                      appointments.available_slots(did, slot.date())[-1]
                                      if appointments.available_slots(did, slot.date()) else slot)
    a = appointments.get(appt_id)
    rx = clinical.complete_consultation(a, {"subjective": "s"}, "Migraine", [
        {"medicine": "Paracetamol 650 mg", "dosage": "1", "frequency": "SOS", "duration": "3 days", "instructions": ""}],
        "Rest", None)
    assert rx
    assert appointments.get(appt_id)["status"] == "completed"
    ok, _ = appointments.add_review(appt_id, pid, 5, "Great")
    assert ok
    rxs = [r for r in clinical.prescriptions_for_patient(pid) if r["id"] == rx]
    assert pdf.prescription_pdf(rxs[0], users.patient_profile(pid))[:4] == b"%PDF"
    inv = db.query_one("SELECT id FROM invoices WHERE appointment_id=?", (appt_id,))
    assert pdf.invoice_pdf(appointments.invoice(inv["id"]))[:4] == b"%PDF"


def test_triage_red_flag_and_routing():
    r = triage.assess(["Cough"], ["Chest pain, pressure or tightness"], 50, 1, 5)
    assert r.level == "emergency"
    r = triage.assess(["Skin rash", "Itching"], [], 30, 1, 2)
    assert r.specialty == "Dermatologist" and r.level == "self_care"
    r = triage.assess(["Fever", "Cough"], [], 8, 4, 6)
    assert r.specialty == "Pediatrician"
    r = triage.assess(["Fever", "Body aches", "Cough", "Headache"], [], 70, 8, 8)
    assert r.level == "urgent"


def test_register_patient_and_doctor():
    ok, msg = auth.register("patient", "Test Person", "test.person@example.com", "Strong@1234")
    assert ok, msg
    ok, _ = auth.register("patient", "Test Person", "test.person@example.com", "Strong@1234")
    assert not ok
    ok, msg = auth.register("doctor", "Dr. New Doc", "new.doc@example.com", "Strong@1234",
                            doctor={"specialty": "Cardiologist", "license_no": "MCI-1"})
    assert ok, msg
    assert any(d["email"] == "new.doc@example.com" for d in users.pending_doctors())


def test_vitals_logic():
    assert clinical.bp_category(118, 76)[0] == "Normal"
    assert clinical.bp_category(135, 85)[0].startswith("High · Stage 1")
    assert clinical.bp_category(185, 100)[0] == "Hypertensive crisis"
    clinical.add_vitals(_uid("patient"), now(), systolic=120, diastolic=80, heart_rate=70)
    assert clinical.latest_vitals(_uid("patient"))["heart_rate"] == 70


# Keep this test LAST: it switches the shared test database to live mode.
def test_live_mode_admin_and_demo_lockout(monkeypatch):
    import core_config
    import core_seed

    monkeypatch.setenv("ADMIN_EMAIL", "owner@clinic.example")
    monkeypatch.setenv("ADMIN_PASSWORD", "weak")
    assert core_seed.ensure_admin() == "weak"
    monkeypatch.setenv("ADMIN_PASSWORD", "Str0ng@Passw0rd")
    assert core_seed.ensure_admin() == "created"
    assert core_seed.ensure_admin() == "exists"

    assert core_seed.disable_demo_accounts() > 0
    ok, _ = auth.login("patient@caresphere.demo", "Patient@123")
    assert not ok

    monkeypatch.setattr(core_config, "DEMO_MODE", False)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception
    labels = [b.label for b in at.button]
    assert "Patient" not in labels and "Admin" not in labels  # demo buttons hidden
    db.execute("UPDATE users SET is_active=1")


def test_every_page_on_empty_live_portal(monkeypatch, tmp_path):
    """A brand-new live deployment: no demo data, one admin, one new doctor, one new patient."""
    import core_config
    import core_seed

    monkeypatch.setattr(core_config, "DB_PATH", tmp_path / "empty.db")
    monkeypatch.setattr(core_config, "DEMO_MODE", False)
    monkeypatch.setenv("ADMIN_EMAIL", "owner@clinic.example")
    monkeypatch.setenv("ADMIN_PASSWORD", "Str0ng@Passw0rd")
    db.init_db()
    assert db.scalar("SELECT COUNT(*) FROM users") == 1
    assert auth.register("doctor", "Dr. New Doctor", "newdoc@clinic.example", "Str0ng@Passw0rd",
                         doctor={"specialty": "Cardiologist", "license_no": "MCI-1"})[0]
    assert auth.register("patient", "New Patient", "newpat@clinic.example", "Str0ng@Passw0rd")[0]
    ids = {r["role"]: r["id"] for r in db.query("SELECT id, role FROM users")}
    for role, pages in PAGES.items():
        for module, func in pages:
            at = AppTest.from_string(_page_script(module, func, ids[role]), default_timeout=60).run()
            assert not at.exception, f"empty portal: {module}.{func} raised: {at.exception}"
    assert core_seed.active_admins() == 1


def test_admin_password_reset():
    admin_id = db.query_one("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1")["id"]
    uid = db.query_one("SELECT id FROM users WHERE email='newpat@clinic.example'") or \
        db.query_one("SELECT id FROM users WHERE role='patient' ORDER BY id DESC LIMIT 1")
    ok, _ = users.admin_set_password(admin_id, uid["id"], "weak")
    assert not ok
    ok, _ = users.admin_set_password(admin_id, uid["id"], "Temp@Pass2026")
    assert ok
    from core_security import verify_password
    assert verify_password("Temp@Pass2026", db.query_one("SELECT password_hash FROM users WHERE id=?", (uid["id"],))["password_hash"])
