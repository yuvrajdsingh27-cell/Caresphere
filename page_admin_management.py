"""Admin tools: users, doctor verification, appointments and audit log."""
from __future__ import annotations

import streamlit as st

import core_analytics as analytics
import core_appointments as appts
import core_nav as nav
import core_ui as ui
import core_users as users
from core_timeutil import nice_dt


def users_page() -> None:
    admin = nav.require_user()
    ui.page_header("Users", "Search, filter and manage every account on the platform.", "manage_accounts")
    df = users.all_users_frame()
    c1, c2, c3 = st.columns([2, 1, 1])
    q = c1.text_input("Search", placeholder="Name, email or city", label_visibility="collapsed")
    role = c2.selectbox("Role", ["All roles", "patient", "doctor", "admin"], label_visibility="collapsed")
    state = c3.selectbox("Status", ["Any status", "Active", "Inactive"], label_visibility="collapsed")
    if q:
        ql = q.lower()
        df = df[df.apply(lambda r: ql in f"{r['full_name']} {r['email']} {r['city']}".lower(), axis=1)]
    if role != "All roles":
        df = df[df["role"] == role]
    if state != "Any status":
        df = df[df["is_active"] == (1 if state == "Active" else 0)]

    ui.stat_row([
        {"label": "Shown", "value": len(df), "icon": "filter_list", "tone": "teal"},
        {"label": "Patients", "value": int((df["role"] == "patient").sum()), "icon": "person", "tone": "indigo"},
        {"label": "Doctors", "value": int((df["role"] == "doctor").sum()), "icon": "stethoscope", "tone": "green"},
        {"label": "Inactive", "value": int((df["is_active"] == 0).sum()), "icon": "block", "tone": "red"},
    ])
    st.write("")
    with ui.card("utable"):
        event = st.dataframe(
            df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key="u_table",
            column_config={
                "id": None, "full_name": "Name", "email": "Email", "role": "Role", "phone": "Phone", "city": "City",
                "is_active": st.column_config.CheckboxColumn("Active"), "created_at": "Joined",
                "last_login": "Last login", "specialty": "Specialty",
                "is_verified": st.column_config.CheckboxColumn("Verified"),
            },
        )
        st.download_button("Export CSV", df.to_csv(index=False).encode(), "users.csv", "text/csv", icon=":material/download:")
    rows = event.selection.rows if event and hasattr(event, "selection") else []
    if rows:
        u = df.iloc[rows[0]]
        with ui.card("uact"):
            st.markdown(f"**{u['full_name']}** · {u['email']} · {u['role']}")
            if int(u["id"]) != admin["id"]:
                with st.popover("Set temporary password", icon=":material/key:"):
                    st.caption("For users who forgot their password. Share it privately; they can change it "
                               "under Profile & settings.")
                    temp = st.text_input("Temporary password", type="password", key=f"tmp_pw_{int(u['id'])}")
                    if st.button("Set password", type="primary", key=f"set_pw_{int(u['id'])}"):
                        ok, msg = users.admin_set_password(admin["id"], int(u["id"]), temp)
                        (st.success if ok else st.error)(msg)
            if int(u["id"]) == admin["id"]:
                st.caption("You can't deactivate your own account.")
            elif u["is_active"]:
                if st.button("Deactivate account", icon=":material/block:"):
                    users.set_active(admin["id"], int(u["id"]), False)
                    st.toast("Account deactivated")
                    st.rerun()
            else:
                if st.button("Reactivate account", type="primary", icon=":material/check_circle:"):
                    users.set_active(admin["id"], int(u["id"]), True)
                    st.toast("Account reactivated")
                    st.rerun()


def verification_page() -> None:
    admin = nav.require_user()
    ui.page_header("Doctor verification", "Review licences before doctors go live to patients.", "verified_user")
    pending = users.pending_doctors()
    if not pending:
        with ui.card("vempty"):
            ui.empty("Verification queue is clear", "New doctor sign-ups will appear here.", "task_alt")
        return
    for d in pending:
        with ui.card(f"vd-{d['id']}"):
            c1, c2 = st.columns([2.4, 1.2], vertical_alignment="center")
            with c1:
                pills = (ui.badge(d["specialty"], "indigo") + ui.badge(f"{d['experience_years']} yrs", "gray")
                         + ui.badge(f"Reg. {d['license_no']}", "amber", "badge"))
                ui.html_block(ui.person_row(d["full_name"], None, f"{d['qualification']} · {d['hospital'] or ''} · {d['city'] or ''}",
                                            f'<div class="cs-pill-row">{pills}</div>', 52))
                st.caption(f"{d['email']} · {d['phone'] or '—'} · applied {nice_dt(d['created_at'])}")
                if d.get("bio"):
                    st.caption(d["bio"])
            with c2:
                if st.button("Approve", key=f"ap{d['id']}", type="primary", icon=":material/verified:", width="stretch"):
                    users.verify_doctor(admin["id"], d["id"], True)
                    st.toast(f"{d['full_name']} verified")
                    st.rerun()
                with st.popover("Reject", icon=":material/cancel:", width="stretch"):
                    note = st.text_input("Reason", key=f"rn{d['id']}", placeholder="e.g. Licence number could not be verified")
                    if st.button("Confirm rejection", key=f"rj{d['id']}"):
                        users.verify_doctor(admin["id"], d["id"], False, note)
                        st.rerun()


def appointments_page() -> None:
    admin = nav.require_user()
    ui.page_header("All appointments", "Monitor bookings across the platform.", "event_note")
    df = appts.all_appointments_frame()
    c1, c2, c3 = st.columns([1.4, 1.4, 2])
    status = c1.multiselect("Status", sorted(df["status"].unique()), placeholder="All statuses")
    spec = c2.multiselect("Specialty", sorted(df["specialty"].unique()), placeholder="All specialties")
    q = c3.text_input("Search patient / doctor", placeholder="Search…")
    if status:
        df = df[df["status"].isin(status)]
    if spec:
        df = df[df["specialty"].isin(spec)]
    if q:
        ql = q.lower()
        df = df[df.apply(lambda r: ql in f"{r['patient']} {r['doctor']}".lower(), axis=1)]
    with ui.card("atable"):
        event = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                             key="adm_appts",
                             column_config={"id": st.column_config.NumberColumn("#", format="%d"),
                                            "fee": st.column_config.NumberColumn("Fee", format="₹%d")})
        st.download_button("Export CSV", df.to_csv(index=False).encode(), "appointments.csv", "text/csv",
                           icon=":material/download:")
    rows = event.selection.rows if event and hasattr(event, "selection") else []
    if rows:
        r = df.iloc[rows[0]]
        if r["status"] in ("confirmed", "pending"):
            with ui.card("aact"):
                st.markdown(f"**#{r['id']}** · {r['patient']} with {r['doctor']} · {nice_dt(r['scheduled_at'])}")
                if st.button("Cancel with full refund", icon=":material/event_busy:"):
                    ok, msg = appts.cancel(int(r["id"]), admin, "Cancelled by platform admin")
                    st.toast(msg)
                    st.rerun()


def audit_page() -> None:
    nav.require_user()
    ui.page_header("Audit log", "Every sign-in, booking and clinical action — traceable.", "policy")
    df = analytics.audit_frame()
    c1, c2 = st.columns([1.5, 2])
    actions = c1.multiselect("Action", sorted(df["action"].unique()), placeholder="All actions")
    q = c2.text_input("Search user or details", placeholder="Search…")
    if actions:
        df = df[df["action"].isin(actions)]
    if q:
        ql = q.lower()
        df = df[df.apply(lambda r: ql in f"{r['user']} {r['details']}".lower(), axis=1)]
    with ui.card("audit"):
        st.dataframe(df, hide_index=True, width="stretch", column_config={"id": None, "created_at": "When"})
        st.download_button("Export CSV", df.to_csv(index=False).encode(), "audit_log.csv", "text/csv",
                           icon=":material/download:")
