"""
APEC PetroTechnic Maintenance Request Service Prototype (Topic No. 10).
Run with one command:
    python app.py
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from flask import (
    Flask,
     flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import db
import notifier
import sla_engine
from i18n import SUPPORTED_LANGS, TRANSLATIONS, get_translator

BASE_DIR = Path(__file__).resolve().parent


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("FLASK_SECRET_KEY", "apec-petrotech-service-desk-2026")

    config_path = BASE_DIR / "config.json"
    if test_config and "CONFIG_OVERRIDE" in test_config:
        service_cfg = test_config["CONFIG_OVERRIDE"]
    else:
        service_cfg = sla_engine.load_config(config_path)

    db_path = (test_config or {}).get("DB_PATH") or db.get_db_path()
    deliver_smtp = (test_config or {}).get("DELIVER_SMTP", True)

    app.config["SERVICE_CFG"] = service_cfg
    app.config["DB_PATH"] = Path(db_path)
    app.config["DELIVER_SMTP"] = deliver_smtp

    # Virtual Demo Clock state (supports x1, x60, x600 speed multipliers offline)
    tz = sla_engine.get_timezone(service_cfg)
    real_now = datetime.now(tz)
    if (test_config or {}).get("INITIAL_VIRTUAL_NOW"):
        initial_virtual = sla_engine.parse_iso_dt(test_config["INITIAL_VIRTUAL_NOW"], service_cfg)
    elif sla_engine.is_within_business_hours(real_now, service_cfg):
        initial_virtual = real_now
    else:
        # Automatically snap initial demo clock into the next active workday morning (09:30)
        # so live SLA countdowns tick immediately even if opened at night or on Sunday!
        initial_virtual = sla_engine.next_business_moment(real_now, service_cfg) + timedelta(minutes=30)

    clock_state: dict[str, Any] = {
        "anchor_monotonic": time.monotonic(),
        "anchor_virtual": initial_virtual,
        "speed": 1,
    }
    app.config["CLOCK_STATE"] = clock_state

    def get_virtual_now() -> datetime:
        st = app.config["CLOCK_STATE"]
        elapsed_real = max(0.0, time.monotonic() - st["anchor_monotonic"])
        return st["anchor_virtual"] + timedelta(seconds=elapsed_real * st["speed"])

    def set_virtual_clock(new_dt: datetime | None = None, new_speed: int | None = None) -> datetime:
        current_v = get_virtual_now()
        st = app.config["CLOCK_STATE"]
        st["anchor_monotonic"] = time.monotonic()
        st["anchor_virtual"] = new_dt if new_dt is not None else current_v
        if new_speed in (1, 60, 600):
            st["speed"] = new_speed
        return st["anchor_virtual"]

    app.get_virtual_now = get_virtual_now  # type: ignore[attr-defined]
    app.set_virtual_clock = set_virtual_clock  # type: ignore[attr-defined]

    # Ensure database schema & reference rooms/users exist; auto-seed on fresh DB unless disabled
    with db.get_connection(app.config["DB_PATH"]) as conn:
        db.init_schema(conn)
        db.sync_reference_data(conn, service_cfg)
        ticket_count = conn.execute("SELECT COUNT(*) AS c FROM tickets").fetchone()["c"]
        latest_created_row = conn.execute("SELECT MAX(created_at) AS m FROM tickets").fetchone()

    if ticket_count == 0 and not (test_config or {}).get("SKIP_AUTO_SEED", False):
        import seed as seed_module

        seed_anchor = seed_module.seed_demo_data(
            db_path=app.config["DB_PATH"],
            config=service_cfg,
            deliver_smtp=False,
        )
        set_virtual_clock(new_dt=seed_anchor, new_speed=1)
    elif latest_created_row and latest_created_row["m"] and not (test_config or {}).get("INITIAL_VIRTUAL_NOW"):
        latest_dt = sla_engine.parse_iso_dt(latest_created_row["m"], service_cfg) + timedelta(minutes=25)
        if get_virtual_now() < latest_dt:
            set_virtual_clock(new_dt=latest_dt, new_speed=1)

    if deliver_smtp and service_cfg.get("smtp", {}).get("use_builtin_sink_if_offline", True):
        notifier.ensure_local_smtp_sink(int(service_cfg["smtp"].get("port", 10255)))

    def get_lang() -> str:
        q_lang = request.args.get("lang", "").lower()
        if q_lang in SUPPORTED_LANGS:
            session["lang"] = q_lang
            return q_lang
        s_lang = session.get("lang", "en")
        return s_lang if s_lang in SUPPORTED_LANGS else "en"

    def get_role() -> str:
        role = session.get("role", "technician")
        return role if role in ("client", "technician", "manager") else "client"

    def status_page_url(ticket_number: str, client_email: str, anchor: str = "") -> str:
        base = request.host_url.rstrip("/") if request else "http://127.0.0.1:5000"
        path = url_for("status_lookup", number=ticket_number, email=client_email)
        return f"{base}{path}{anchor}"

    def check_and_dispatch_sla_alerts(conn, now_dt: datetime) -> int:
        """Check all open tickets for 75% warning and 100% breach milestones."""
        cfg = app.config["SERVICE_CFG"]
        rows = conn.execute(
            """
            SELECT t.*, l.name AS location_name, u.email AS tech_email
            FROM tickets t
            JOIN locations l ON l.id = t.location_id
            LEFT JOIN users u ON u.id = t.assigned_to
            WHERE t.status NOT IN ('Resolved', 'Closed')
            """
        ).fetchall()

        all_techs = [
            r["email"]
            for r in conn.execute("SELECT email FROM users WHERE role = 'technician'").fetchall()
        ]
        managers = [
            r["email"]
            for r in conn.execute("SELECT email FROM users WHERE role = 'manager'").fetchall()
        ]

        dispatched = 0
        now_iso = now_dt.isoformat(timespec="seconds")

        for row in rows:
            t_dict = dict(row)
            sla = sla_engine.evaluate_ticket_sla(t_dict, now_dt, cfg)
            tech_recipients = [t_dict["tech_email"]] if t_dict.get("tech_email") else all_techs

            if (sla["is_warning"] or sla["is_breached"]) and not t_dict["sla_75_notified"]:
                time_left_words = sla_engine.format_duration_full_words(
                    max(60.0, sla["remaining_seconds"])
                )
                expected_words = sla_engine.format_plain_datetime(
                    sla["effective_resolution_due_dt"], cfg, "en"
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=t_dict["id"],
                    event_time=now_iso,
                    template_key="sla_warning_75",
                    recipients=tech_recipients,
                    context={
                        "ticket_number": t_dict["number"],
                        "location_name": t_dict["location_name"],
                        "time_left_words": time_left_words,
                        "expected_fix_words": expected_words,
                    },
                    config=cfg,
                    deliver_smtp=app.config["DELIVER_SMTP"],
                )
                db.add_event(
                    conn,
                    t_dict["id"],
                    now_iso,
                    "sla_warning",
                    "Promised repair time reached 75 percent; warning sent to specialist.",
                )
                conn.execute(
                    "UPDATE tickets SET sla_75_notified = 1 WHERE id = ?",
                    (t_dict["id"],),
                )
                conn.commit()
                dispatched += 1

            if sla["is_breached"] and not t_dict["sla_breach_notified"]:
                overdue_words = sla_engine.format_duration_full_words(
                    max(60.0, sla["overdue_seconds"])
                )
                expected_words = sla_engine.format_plain_datetime(
                    sla["effective_resolution_due_dt"], cfg, "en"
                )
                escalation_recipients = list(dict.fromkeys(tech_recipients + managers))
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=t_dict["id"],
                    event_time=now_iso,
                    template_key="sla_breached",
                    recipients=escalation_recipients,
                    context={
                        "ticket_number": t_dict["number"],
                        "location_name": t_dict["location_name"],
                        "expected_fix_words": expected_words,
                        "overdue_words": overdue_words,
                    },
                    config=cfg,
                    deliver_smtp=app.config["DELIVER_SMTP"],
                )
                db.add_event(
                    conn,
                    t_dict["id"],
                    now_iso,
                    "sla_breached",
                    f"Promised deadline missed (overdue by {overdue_words}); escalated to specialist and manager.",
                )
                conn.execute(
                    "UPDATE tickets SET sla_breach_notified = 1 WHERE id = ?",
                    (t_dict["id"],),
                )
                conn.commit()
                dispatched += 1

        return dispatched

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        lang = get_lang()
        t = get_translator(lang)
        now_v = get_virtual_now()
        cfg = app.config["SERVICE_CFG"]
        return {
            "lang": lang,
            "t": t,
            "i18n_json": TRANSLATIONS[lang],
            "active_role": get_role(),
            "demo_speed": app.config["CLOCK_STATE"]["speed"],
            "virtual_now_iso": now_v.isoformat(timespec="seconds"),
            "virtual_now_display": now_v.strftime("%a %d %b %Y, %H:%M:%S"),
            "is_business_now": sla_engine.is_within_business_hours(now_v, cfg),
            "college_name": cfg.get("college_name", "APEC PetroTechnic Higher College"),
        }

    @app.route("/set-lang/<lang_code>")
    def set_language(lang_code: str):
        if lang_code in SUPPORTED_LANGS:
            session["lang"] = lang_code
        ref = request.referrer
        if ref and ref.startswith(request.host_url):
            return redirect(ref)
        return redirect(url_for("request_form"))

    @app.route("/set-role", methods=["POST"])
    def set_role():
        role = request.form.get("role", "client")
        if role in ("client", "technician", "manager"):
            session["role"] = role
        ref = request.referrer
        if ref and ref.startswith(request.host_url):
            return redirect(ref)
        return redirect(url_for("admin_tickets" if role != "client" else "request_form"))

    @app.route("/", methods=["GET"])
    def request_form():
        cfg = app.config["SERVICE_CFG"]
        with db.get_connection(app.config["DB_PATH"]) as conn:
            locations = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM locations ORDER BY pavilion ASC, floor ASC, room_code ASC"
                ).fetchall()
            ]
            created_ticket = None
            created_number = request.args.get("created")
            if created_number:
                row = conn.execute(
                    """
                    SELECT t.*, l.name AS location_name
                    FROM tickets t
                    JOIN locations l ON l.id = t.location_id
                    WHERE t.number = ?
                    """,
                    (created_number,),
                ).fetchone()
                if row:
                    created_ticket = dict(row)
                    created_ticket["plain_deadline"] = sla_engine.format_plain_datetime(
                        created_ticket["resolution_due"], cfg, get_lang()
                    )

        pavilions = sorted({loc["pavilion"] for loc in locations if loc["pavilion"]})
        return render_template(
            "request_form.html",
            locations=locations,
            pavilions=pavilions,
            categories=cfg["categories"],
            created_ticket=created_ticket,
            form_data={},
            errors=[],
        )

    @app.route("/submit", methods=["POST"])
    def submit_request():
        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()
        now_iso = now_v.isoformat(timespec="seconds")

        with db.get_connection(app.config["DB_PATH"]) as conn:
            locations = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM locations ORDER BY pavilion ASC, floor ASC, room_code ASC"
                ).fetchall()
            ]
            loc_map = {loc["id"]: loc for loc in locations}
            cleaned, errors = db.validate_ticket_input(
                request.form,
                valid_location_ids=set(loc_map.keys()),
                valid_categories=set(cfg["categories"]),
            )

            if errors:
                pavilions = sorted({loc["pavilion"] for loc in locations if loc["pavilion"]})
                return (
                    render_template(
                        "request_form.html",
                        locations=locations,
                        pavilions=pavilions,
                        categories=cfg["categories"],
                        created_ticket=None,
                        form_data=dict(request.form),
                        errors=errors,
                    ),
                    400,
                )

            loc = loc_map[cleaned["location_id"]]
            priority, priority_reason = sla_engine.calculate_priority(
                impact=cleaned["impact"],
                urgency=cleaned["urgency"],
                is_critical_location=bool(loc["critical"]),
                config=cfg,
                location_name=loc["name"],
            )
            resp_due, res_due = sla_engine.compute_initial_deadlines(now_v, priority, cfg)
            ticket_number = db.generate_next_ticket_number(
                conn, year=now_v.year, prefix=cfg.get("ticket_prefix", "TO")
            )

            cur = conn.execute(
                """
                INSERT INTO tickets (
                    number, client_name, client_email, location_id, category,
                    description, impact, urgency, priority, priority_reason,
                    status, assigned_to, created_at, response_due, resolution_due,
                    responded_at, resolved_at, paused_total, paused_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'New', NULL, ?, ?, ?, NULL, NULL, 0, NULL)
                """,
                (
                    ticket_number,
                    cleaned["client_name"],
                    cleaned["client_email"],
                    cleaned["location_id"],
                    cleaned["category"],
                    cleaned["description"],
                    cleaned["impact"],
                    cleaned["urgency"],
                    priority,
                    priority_reason,
                    now_iso,
                    resp_due.isoformat(timespec="seconds"),
                    res_due.isoformat(timespec="seconds"),
                ),
            )
            ticket_id = int(cur.lastrowid)
            db.add_event(
                conn,
                ticket_id,
                now_iso,
                "created",
                f"Request submitted by {cleaned['client_name']} ({priority}: {priority_reason}).",
            )

            priority_words = cfg["sla_targets"][priority]["plain_label"]
            expected_words = sla_engine.format_plain_datetime(res_due, cfg, "en")
            notifier.send_and_log_notification(
                conn=conn,
                ticket_id=ticket_id,
                event_time=now_iso,
                template_key="ticket_created",
                recipients=[cleaned["client_email"]],
                context={
                    "client_name": cleaned["client_name"],
                    "ticket_number": ticket_number,
                    "location_name": loc["name"],
                    "priority_words": priority_words,
                    "expected_fix_words": expected_words,
                    "status_url": status_page_url(ticket_number, cleaned["client_email"]),
                },
                config=cfg,
                deliver_smtp=app.config["DELIVER_SMTP"],
            )
            conn.commit()

        return redirect(url_for("request_form", created=ticket_number))

    @app.route("/status", methods=["GET"])
    def status_lookup():
        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()
        number = (request.args.get("number") or "").strip().upper()
        email = (request.args.get("email") or "").strip().lower()

        ticket_view = None
        events: list[dict[str, Any]] = []
        lookup_error = ""

        with db.get_connection(app.config["DB_PATH"]) as conn:
            check_and_dispatch_sla_alerts(conn, now_v)
            sample_tickets = [
                dict(r)
                for r in conn.execute(
                    "SELECT number, client_email, priority, status FROM tickets ORDER BY id ASC LIMIT 6"
                ).fetchall()
            ]
            if number and email:
                row = conn.execute(
                    """
                    SELECT t.*, l.name AS location_name, u.name AS assigned_name
                    FROM tickets t
                    JOIN locations l ON l.id = t.location_id
                    LEFT JOIN users u ON u.id = t.assigned_to
                    WHERE UPPER(t.number) = ? AND LOWER(t.client_email) = ?
                    """,
                    (number, email),
                ).fetchone()
                if row:
                    ticket_view = dict(row)
                    sla = sla_engine.evaluate_ticket_sla(ticket_view, now_v, cfg)
                    ticket_view["sla"] = sla
                    ticket_view["plain_deadline"] = sla_engine.format_plain_datetime(
                        sla["effective_resolution_due_dt"], cfg, get_lang()
                    )
                    ticket_view["time_left_words"] = sla_engine.format_duration_full_words(
                        sla["remaining_seconds"], get_lang()
                    )
                    ticket_view["overdue_words"] = sla_engine.format_duration_full_words(
                        sla["overdue_seconds"], get_lang()
                    )
                    events = [
                        dict(e)
                        for e in conn.execute(
                            "SELECT * FROM events WHERE ticket_id = ? ORDER BY id ASC",
                            (ticket_view["id"],),
                        ).fetchall()
                    ]
                else:
                    lookup_error = "No matching request found for that ticket number and email."

        return render_template(
            "status_lookup.html",
            number=number,
            email=email,
            ticket=ticket_view,
            events=events,
            lookup_error=lookup_error,
            sample_tickets=sample_tickets,
        )

    @app.route("/status/action", methods=["POST"])
    def client_status_action():
        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()
        now_iso = now_v.isoformat(timespec="seconds")

        number = (request.form.get("number") or "").strip().upper()
        email = (request.form.get("email") or "").strip().lower()
        action = (request.form.get("action") or "").strip()
        note = (request.form.get("note") or "").strip()

        with db.get_connection(app.config["DB_PATH"]) as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE UPPER(number) = ? AND LOWER(client_email) = ?",
                (number, email),
            ).fetchone()
            if not row:
                return redirect(url_for("status_lookup", number=number, email=email))

            t_dict = dict(row)
            tid = t_dict["id"]

            if action == "confirm_close" and t_dict["status"] == "Resolved":
                conn.execute("UPDATE tickets SET status = 'Closed' WHERE id = ?", (tid,))
                db.add_event(
                    conn,
                    tid,
                    now_iso,
                    "closed",
                    "Client confirmed that the repair is working properly; request closed.",
                )
                conn.commit()

            elif action == "reopen" and t_dict["status"] in ("Resolved", "Closed"):
                # Treat time spent while Resolved before reopening as paused so active SLA resumes cleanly
                pause_calc = sla_engine.apply_pause_resume(
                    created_at=t_dict["created_at"],
                    priority=t_dict["priority"],
                    paused_total_seconds=t_dict["paused_total"],
                    paused_at=t_dict["resolved_at"],
                    resumed_at=now_v,
                    responded_at=t_dict["responded_at"],
                    config=cfg,
                )
                conn.execute(
                    """
                    UPDATE tickets
                    SET status = 'In progress',
                        resolved_at = NULL,
                        paused_total = ?,
                        paused_at = NULL,
                        resolution_due = ?
                    WHERE id = ?
                    """,
                    (
                        pause_calc["paused_total"],
                        pause_calc["resolution_due"].isoformat(timespec="seconds"),
                        tid,
                    ),
                )
                reason_text = f" ({note})" if note else ""
                db.add_event(
                    conn,
                    tid,
                    now_iso,
                    "reopened",
                    f"Client reopened request because the issue persisted{reason_text}.",
                )
                conn.commit()

            elif action == "client_reply" and t_dict["status"] == "Waiting for client":
                pause_calc = sla_engine.apply_pause_resume(
                    created_at=t_dict["created_at"],
                    priority=t_dict["priority"],
                    paused_total_seconds=t_dict["paused_total"],
                    paused_at=t_dict["paused_at"],
                    resumed_at=now_v,
                    responded_at=t_dict["responded_at"],
                    config=cfg,
                )
                conn.execute(
                    """
                    UPDATE tickets
                    SET status = 'In progress',
                        paused_total = ?,
                        paused_at = NULL,
                        response_due = ?,
                        resolution_due = ?
                    WHERE id = ?
                    """,
                    (
                        pause_calc["paused_total"],
                        pause_calc["response_due"].isoformat(timespec="seconds"),
                        pause_calc["resolution_due"].isoformat(timespec="seconds"),
                        tid,
                    ),
                )
                reply_msg = note if note else "Client provided requested details."
                db.add_event(
                    conn,
                    tid,
                    now_iso,
                    "client_reply",
                    f"Client replied: {reply_msg} (Timer resumed).",
                )
                conn.commit()

        return redirect(url_for("status_lookup", number=number, email=email))

    @app.route("/admin", methods=["GET"])
    def admin_tickets():
        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()

        f_status = request.args.get("status", "").strip()
        f_priority = request.args.get("priority", "").strip()
        f_location = request.args.get("location", "").strip()

        with db.get_connection(app.config["DB_PATH"]) as conn:
            check_and_dispatch_sla_alerts(conn, now_v)

            query = """
                SELECT t.*, l.name AS location_name, l.pavilion, l.critical,
                       u.name AS assigned_name
                FROM tickets t
                JOIN locations l ON l.id = t.location_id
                LEFT JOIN users u ON u.id = t.assigned_to
                WHERE 1 = 1
            """
            params: list[Any] = []
            if f_status:
                query += " AND t.status = ?"
                params.append(f_status)
            if f_priority:
                query += " AND t.priority = ?"
                params.append(f_priority)
            if f_location:
                if f_location in ("Pavilion 9", "Pavilion 10"):
                    query += " AND l.pavilion = ?"
                    params.append(f_location)
                else:
                    try:
                        query += " AND t.location_id = ?"
                        params.append(int(f_location))
                    except ValueError:
                        pass

            rows = conn.execute(query, params).fetchall()
            technicians = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM users WHERE role IN ('technician', 'manager') ORDER BY role DESC, id ASC"
                ).fetchall()
            ]
            locations = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM locations ORDER BY pavilion ASC, floor ASC, room_code ASC"
                ).fetchall()
            ]
            notifications = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT n.*, t.number AS ticket_number
                    FROM notifications n
                    JOIN tickets t ON t.id = n.ticket_id
                    ORDER BY n.id DESC
                    LIMIT 60
                    """
                ).fetchall()
            ]

        enriched: list[dict[str, Any]] = []
        prio_rank = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
        for r in rows:
            item = dict(r)
            sla = sla_engine.evaluate_ticket_sla(item, now_v, cfg)
            item["sla"] = sla
            item["plain_deadline"] = sla_engine.format_plain_datetime(
                sla["effective_resolution_due_dt"], cfg, get_lang()
            )
            item["time_left_words"] = sla_engine.format_duration_full_words(
                sla["remaining_seconds"], get_lang()
            )
            item["overdue_words"] = sla_engine.format_duration_full_words(
                sla["overdue_seconds"], get_lang()
            )
            enriched.append(item)

        # FR5: Ticket list sorted by priority, then by time left to deadline
        enriched.sort(
            key=lambda x: (
                prio_rank.get(x["priority"], 9),
                1 if x["status"] in ("Resolved", "Closed") else 0,
                x["sla"]["remaining_seconds"],
            )
        )

        return render_template(
            "admin_tickets.html",
            tickets=enriched,
            technicians=technicians,
            locations=locations,
            notifications=notifications,
            filters={"status": f_status, "priority": f_priority, "location": f_location},
            statuses=["New", "In progress", "Waiting for client", "Resolved", "Closed"],
        )

    @app.route("/admin/ticket/<int:ticket_id>/update", methods=["POST"])
    def admin_update_ticket(ticket_id: int):
        if get_role() == "client":
            return "Technician or manager role required", 403

        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()
        now_iso = now_v.isoformat(timespec="seconds")

        new_status = (request.form.get("status") or "").strip()
        assigned_raw = (request.form.get("assigned_to") or "").strip()
        comment = (request.form.get("comment") or "").strip()

        valid_statuses = {"New", "In progress", "Waiting for client", "Resolved", "Closed"}

        with db.get_connection(app.config["DB_PATH"]) as conn:
            row = conn.execute(
                """
                SELECT t.*, l.name AS location_name
                FROM tickets t
                JOIN locations l ON l.id = t.location_id
                WHERE t.id = ?
                """,
                (ticket_id,),
            ).fetchone()
            if not row:
                return redirect(url_for("admin_tickets"))

            ticket = dict(row)
            old_status = ticket["status"]
            old_assigned = ticket["assigned_to"]

            new_assigned = int(assigned_raw) if assigned_raw.isdigit() else None
            target_status = new_status if new_status in valid_statuses else old_status

            # Auto-promote New -> In progress when assigning a technician if status was left as New
            if new_assigned and old_assigned is None and old_status == "New" and target_status == "New":
                target_status = "In progress"

            responded_at = ticket["responded_at"]
            resolved_at = ticket["resolved_at"]
            paused_total = float(ticket["paused_total"] or 0.0)
            paused_at = ticket["paused_at"]
            resp_due_str = ticket["response_due"]
            res_due_str = ticket["resolution_due"]

            if (new_assigned and not old_assigned) or (
                target_status in ("In progress", "Waiting for client", "Resolved") and not responded_at
            ):
                responded_at = now_iso

            # Leaving 'Waiting for client' -> resume timer & shift deadline
            if old_status == "Waiting for client" and target_status != "Waiting for client":
                pause_calc = sla_engine.apply_pause_resume(
                    created_at=ticket["created_at"],
                    priority=ticket["priority"],
                    paused_total_seconds=paused_total,
                    paused_at=paused_at,
                    resumed_at=now_v,
                    responded_at=responded_at,
                    config=cfg,
                )
                paused_total = pause_calc["paused_total"]
                paused_at = None
                resp_due_str = pause_calc["response_due"].isoformat(timespec="seconds")
                res_due_str = pause_calc["resolution_due"].isoformat(timespec="seconds")

            # Entering 'Waiting for client' -> pause timer
            if target_status == "Waiting for client" and old_status != "Waiting for client":
                paused_at = now_iso

            # Entering 'Resolved' -> stop timer
            if target_status == "Resolved" and old_status != "Resolved":
                resolved_at = now_iso
            elif target_status in ("New", "In progress", "Waiting for client"):
                resolved_at = None

            conn.execute(
                """
                UPDATE tickets
                SET status = ?,
                    assigned_to = ?,
                    responded_at = ?,
                    resolved_at = ?,
                    paused_total = ?,
                    paused_at = ?,
                    response_due = ?,
                    resolution_due = ?
                WHERE id = ?
                """,
                (
                    target_status,
                    new_assigned,
                    responded_at,
                    resolved_at,
                    paused_total,
                    paused_at,
                    resp_due_str,
                    res_due_str,
                    ticket_id,
                ),
            )

            tech_name = "Service Desk Specialist"
            if new_assigned:
                u_row = conn.execute("SELECT name FROM users WHERE id = ?", (new_assigned,)).fetchone()
                if u_row:
                    tech_name = u_row["name"]

            changes: list[str] = []
            if new_assigned != old_assigned:
                changes.append(f"Assigned to {tech_name}")
            if target_status != old_status:
                changes.append(f"Status changed from '{old_status}' to '{target_status}'")
            if comment:
                changes.append(f"Note: {comment}")
            if changes:
                db.add_event(conn, ticket_id, now_iso, "updated", "; ".join(changes))

            expected_words = sla_engine.format_plain_datetime(res_due_str, cfg, "en")
            started_words = sla_engine.format_plain_datetime(now_v, cfg, "en")

            # Dispatch FR4 client notifications on stage changes
            if target_status == "Waiting for client" and old_status != "Waiting for client":
                needed_text = (
                    db.sanitize_text(comment)
                    if comment
                    else "Please confirm room access or provide extra details about the issue"
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=ticket_id,
                    event_time=now_iso,
                    template_key="waiting_for_client",
                    recipients=[ticket["client_email"]],
                    context={
                        "client_name": ticket["client_name"],
                        "ticket_number": ticket["number"],
                        "location_name": ticket["location_name"],
                        "needed_from_client": needed_text,
                        "status_url": status_page_url(ticket["number"], ticket["client_email"]),
                    },
                    config=cfg,
                    deliver_smtp=app.config["DELIVER_SMTP"],
                )
            elif target_status == "Resolved" and old_status != "Resolved":
                res_note = (
                    db.sanitize_text(comment)
                    if comment
                    else "Equipment was inspected, repaired, and verified operational"
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=ticket_id,
                    event_time=now_iso,
                    template_key="resolved",
                    recipients=[ticket["client_email"]],
                    context={
                        "client_name": ticket["client_name"],
                        "ticket_number": ticket["number"],
                        "location_name": ticket["location_name"],
                        "resolution_note": res_note,
                        "confirm_or_reopen_url": status_page_url(
                            ticket["number"], ticket["client_email"], "#confirm-section"
                        ),
                    },
                    config=cfg,
                    deliver_smtp=app.config["DELIVER_SMTP"],
                )
            elif (new_assigned and new_assigned != old_assigned) or (
                target_status == "In progress" and old_status == "New"
            ):
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=ticket_id,
                    event_time=now_iso,
                    template_key="technician_assigned",
                    recipients=[ticket["client_email"]],
                    context={
                        "client_name": ticket["client_name"],
                        "technician_name": tech_name,
                        "ticket_number": ticket["number"],
                        "started_words": started_words,
                        "expected_fix_words": expected_words,
                        "status_url": status_page_url(ticket["number"], ticket["client_email"]),
                    },
                    config=cfg,
                    deliver_smtp=app.config["DELIVER_SMTP"],
                )

            conn.commit()
            check_and_dispatch_sla_alerts(conn, now_v)

        return redirect(url_for("admin_tickets"))

    @app.route("/stats", methods=["GET"])
    def statistics_dashboard():
        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()

        with db.get_connection(app.config["DB_PATH"]) as conn:
            check_and_dispatch_sla_alerts(conn, now_v)
            rows = conn.execute(
                """
                SELECT t.*, l.name AS location_name, l.pavilion
                FROM tickets t
                JOIN locations l ON l.id = t.location_id
                ORDER BY t.id ASC
                """
            ).fetchall()
            loc_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM locations ORDER BY pavilion ASC, floor ASC, room_code ASC"
                ).fetchall()
            ]

        total = len(rows)
        by_priority = {"P1": 0, "P2": 0, "P3": 0, "P4": 0}
        by_category = {c: 0 for c in cfg["categories"]}
        within_sla_all = 0
        resolved_count = 0
        resolved_within_sla = 0
        breached_tickets: list[dict[str, Any]] = []
        resp_durations_min: list[float] = []
        res_durations_hours: list[float] = []

        for r in rows:
            item = dict(r)
            sla = sla_engine.evaluate_ticket_sla(item, now_v, cfg)
            item["sla"] = sla
            by_priority[item["priority"]] = by_priority.get(item["priority"], 0) + 1
            by_category[item["category"]] = by_category.get(item["category"], 0) + 1

            if not sla["is_breached"]:
                within_sla_all += 1
            else:
                item["overdue_words"] = sla_engine.format_duration_full_words(
                    sla["overdue_seconds"], get_lang()
                )
                breached_tickets.append(item)

            if item["responded_at"]:
                resp_sec = sla_engine.business_seconds_between(
                    item["created_at"], item["responded_at"], cfg
                )
                resp_durations_min.append(resp_sec / 60.0)

            if item["status"] in ("Resolved", "Closed") and item["resolved_at"]:
                resolved_count += 1
                if not sla["is_breached"]:
                    resolved_within_sla += 1
                res_durations_hours.append(sla["elapsed_seconds"] / 3600.0)

        overall_sla_pct = round((within_sla_all / total * 100.0), 1) if total else 100.0
        resolved_sla_pct = (
            round((resolved_within_sla / resolved_count * 100.0), 1) if resolved_count else 100.0
        )
        avg_resp_min = (
            round(sum(resp_durations_min) / len(resp_durations_min), 1) if resp_durations_min else 0.0
        )
        avg_res_hours = (
            round(sum(res_durations_hours) / len(res_durations_hours), 2)
            if res_durations_hours
            else 0.0
        )

        pavilions_grouped: dict[str, list[dict[str, Any]]] = {}
        for loc in loc_rows:
            pavilions_grouped.setdefault(loc["pavilion"], []).append(loc)

        return render_template(
            "stats.html",
            total=total,
            within_sla_all=within_sla_all,
            overall_sla_pct=overall_sla_pct,
            resolved_count=resolved_count,
            resolved_within_sla=resolved_within_sla,
            resolved_sla_pct=resolved_sla_pct,
            avg_resp_min=avg_resp_min,
            avg_res_hours=avg_res_hours,
            breached_count=len(breached_tickets),
            breached_tickets=breached_tickets,
            by_priority=by_priority,
            by_category=by_category,
            pavilions_grouped=pavilions_grouped,
            business_calendar=cfg["business_calendar"],
        )

    @app.route("/api/sla-tick", methods=["GET"])
    def api_sla_tick():
        cfg = app.config["SERVICE_CFG"]
        now_v = get_virtual_now()
        lang = get_lang()

        with db.get_connection(app.config["DB_PATH"]) as conn:
            new_alerts = check_and_dispatch_sla_alerts(conn, now_v)
            rows = conn.execute("SELECT * FROM tickets").fetchall()
            notif_count = conn.execute("SELECT COUNT(*) AS c FROM notifications").fetchone()["c"]

        tickets_payload: dict[str, Any] = {}
        for r in rows:
            item = dict(r)
            sla = sla_engine.evaluate_ticket_sla(item, now_v, cfg)
            tickets_payload[str(item["id"])] = {
                "id": item["id"],
                "number": item["number"],
                "status": item["status"],
                "color": sla["color"],
                "percent_used": sla["percent_used"],
                "percent_capped": sla["percent_capped"],
                "remaining_seconds": sla["remaining_seconds"],
                "overdue_seconds": sla["overdue_seconds"],
                "is_paused": sla["is_paused"],
                "is_stopped": sla["is_stopped"],
                "is_breached": sla["is_breached"],
                "time_left_words": sla_engine.format_duration_full_words(
                    sla["remaining_seconds"], lang
                ),
                "overdue_words": sla_engine.format_duration_full_words(
                    sla["overdue_seconds"], lang
                ),
                "plain_deadline": sla_engine.format_plain_datetime(
                    sla["effective_resolution_due_dt"], cfg, lang
                ),
            }

        return jsonify(
            {
                "now_iso": now_v.isoformat(timespec="seconds"),
                "now_display": now_v.strftime("%a %d %b %Y, %H:%M:%S"),
                "is_business_now": sla_engine.is_within_business_hours(now_v, cfg),
                "speed": app.config["CLOCK_STATE"]["speed"],
                "new_alerts": new_alerts,
                "notification_count": notif_count,
                "tickets": tickets_payload,
            }
        )

    @app.route("/api/demo/clock", methods=["POST"])
    def api_demo_clock():
        cfg = app.config["SERVICE_CFG"]
        payload = request.get_json(silent=True) or request.form
        action = payload.get("action", "")
        speed_raw = payload.get("speed")

        if speed_raw is not None:
            try:
                sp = int(speed_raw)
                if sp in (1, 60, 600):
                    set_virtual_clock(new_speed=sp)
            except ValueError:
                pass

        if action == "snap_workday":
            cur = get_virtual_now()
            next_biz = sla_engine.next_business_moment(cur + timedelta(minutes=1), cfg)
            if not sla_engine.is_within_business_hours(cur, cfg):
                snapped = next_biz + timedelta(minutes=30)
            else:
                snapped = cur
            set_virtual_clock(new_dt=snapped)
        elif action == "advance_30m":
            cur = get_virtual_now()
            advanced = sla_engine.add_business_minutes(cur, 30, cfg)
            set_virtual_clock(new_dt=advanced)

        now_v = get_virtual_now()
        return jsonify(
            {
                "ok": True,
                "now_iso": now_v.isoformat(timespec="seconds"),
                "now_display": now_v.strftime("%a %d %b %Y, %H:%M:%S"),
                "speed": app.config["CLOCK_STATE"]["speed"],
                "is_business_now": sla_engine.is_within_business_hours(now_v, cfg),
            }
        )

    @app.route("/api/demo/reset", methods=["POST"])
    def api_demo_reset():
        import seed as seed_module

        anchor = seed_module.seed_demo_data(
            db_path=app.config["DB_PATH"],
            config=app.config["SERVICE_CFG"],
            deliver_smtp=app.config["DELIVER_SMTP"],
            reset_existing=True,
        )
        set_virtual_clock(new_dt=anchor, new_speed=1)
        return jsonify({"ok": True, "now_iso": anchor.isoformat(timespec="seconds")})

    return app


if __name__ == "__main__":
    flask_app = create_app()
    port = int(os.environ.get("PORT", 5000))
    print(f"Starting APEC PetroTechnic Maintenance Request Service on http://127.0.0.1:{port}")
    flask_app.run(host="127.0.0.1", port=port, debug=False)

