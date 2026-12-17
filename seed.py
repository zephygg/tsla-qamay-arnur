"""
One-command demo data loader for APEC PetroTechnic Maintenance Request Service.
Creates 10 realistic tickets across Pavilions 9 & 10 covering:
- Every priority: 1 x P1 (10%), 2 x P2 (20%), 4 x P3 (40%), 3 x P4 (30%)
- Every equipment category: projector, pc (Lenovo ThinkStation), network, printer, board, other (AC)
- Critical-location priority bump demonstration (Room 201 Exam Lab & Room 105 Server Room)
- At least 1 paused ('Waiting for client') ticket and 1 breached ticket
- 90.0% overall SLA compliance (9 of 10 within SLA; 7 of 7 resolved tickets within SLA = 100%)

Usage:
    python seed.py
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import db
import notifier
import sla_engine

# Demo reference time: Friday 18 December 2026 at 10:30 Asia/Atyrau (active campus workday)
DEMO_ANCHOR_ISO = "2026-12-18T10:30:00+05:00"


def _find_location_id(conn, pavilion: str, room_code: str) -> tuple[int, str, bool]:
    row = conn.execute(
        "SELECT id, name, critical FROM locations WHERE pavilion = ? AND room_code = ?",
        (pavilion, room_code),
    ).fetchone()
    if not row:
        raise RuntimeError(f"Location not found in DB: {pavilion} room {room_code}")
    return int(row["id"]), str(row["name"]), bool(row["critical"])


def seed_demo_data(
    db_path: str | Path | None = None,
    config: dict[str, Any] | None = None,
    deliver_smtp: bool = False,
    reset_existing: bool = True,
) -> datetime:
    cfg = config or sla_engine.load_config()
    anchor_dt = sla_engine.parse_iso_dt(DEMO_ANCHOR_ISO, cfg)

    with db.get_connection(db_path) as conn:
        db.init_schema(conn)
        if reset_existing:
            conn.executescript(
                """
                DELETE FROM notifications;
                DELETE FROM events;
                DELETE FROM tickets;
                DELETE FROM sqlite_sequence WHERE name IN ('tickets', 'events', 'notifications');
                """
            )
            conn.commit()
        db.sync_reference_data(conn, cfg)

        tech1 = conn.execute(
            "SELECT id, name, email FROM users WHERE role = 'technician' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        tech2 = conn.execute(
            "SELECT id, name, email FROM users WHERE role = 'technician' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        manager = conn.execute(
            "SELECT id, name, email FROM users WHERE role = 'manager' LIMIT 1"
        ).fetchone()

        t1_id, t1_name, t1_email = int(tech1["id"]), tech1["name"], tech1["email"]
        t2_id, t2_name, t2_email = int(tech2["id"]), tech2["name"], tech2["email"]
        mgr_email = manager["email"]

        # 10 carefully engineered APEC PetroTechnic tickets
        specs = [
            # 1. P1 (High x High, Critical Room cap stays P1) - Network - Resolved within 4h SLA (1h 40m)
            {
                "number": "TO-2026-0001",
                "client_name": "Aidarbek Nurlanov",
                "client_email": "a.nurlanov@apec.edu.kz",
                "pavilion": "Pavilion 9",
                "room": "105",
                "category": "network",
                "description": "Core distribution switch uplink dropped in Pavilion 9 Room 105; all classroom workstations lost local network connectivity during morning classes.",
                "impact": "high",
                "urgency": "high",
                "status": "Resolved",
                "assigned_to": t1_id,
                "assigned_name": t1_name,
                "created_at": "2026-12-15T09:15:00+05:00",
                "responded_at": "2026-12-15T09:24:00+05:00",
                "resolved_at": "2026-12-15T10:55:00+05:00",
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "Replaced faulty fiber transceiver module on core switch port 24 and verified uplink across floors 1 to 3.",
            },
            # 2. P2 (Medium x High) - Projector - Resolved within 8h SLA (1h 50m)
            {
                "number": "TO-2026-0002",
                "client_name": "Saule Karimova",
                "client_email": "s.karimova@apec.edu.kz",
                "pavilion": "Pavilion 9",
                "room": "208",
                "category": "projector",
                "description": "Ceiling projector shuts down with overheating lamp indicator two minutes after power-on while a lecture group is seated.",
                "impact": "medium",
                "urgency": "high",
                "status": "Resolved",
                "assigned_to": t1_id,
                "assigned_name": t1_name,
                "created_at": "2026-12-15T10:00:00+05:00",
                "responded_at": "2026-12-15T10:18:00+05:00",
                "resolved_at": "2026-12-15T11:50:00+05:00",
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "Cleaned clogged intake dust filter, reset thermal sensor, and ran a thirty minute projection stability test.",
            },
            # 3. P2 via Critical Bump! (Medium x Medium = P3 -> Critical Room 201 Exam Lab -> P2) - Active In Progress (Green, 1h 15m used of 8h)
            {
                "number": "TO-2026-0003",
                "client_name": "Qamay Arnur",
                "client_email": "qamay.arnur@apec.edu.kz",
                "pavilion": "Pavilion 9",
                "room": "201",
                "category": "pc",
                "description": "Three Lenovo ThinkStation workstations in Exam Lab 201 fail to boot into the programming environment ahead of tomorrow's practical assessment.",
                "impact": "medium",
                "urgency": "medium",
                "status": "In progress",
                "assigned_to": t1_id,
                "assigned_name": t1_name,
                "created_at": "2026-12-18T09:15:00+05:00",
                "responded_at": "2026-12-18T09:30:00+05:00",
                "resolved_at": None,
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "",
            },
            # 4. P3 (Medium x Medium) - Interactive Board - PAUSED ('Waiting for client')
            {
                "number": "TO-2026-0004",
                "client_name": "Dana Tulemisova",
                "client_email": "d.tulemisova@apec.edu.kz",
                "pavilion": "Pavilion 10",
                "room": "305",
                "category": "board",
                "description": "Interactive board touch calibration is shifted by ten centimeters on the right half of the screen; needed before tomorrow afternoon seminar.",
                "impact": "medium",
                "urgency": "medium",
                "status": "Waiting for client",
                "assigned_to": t2_id,
                "assigned_name": t2_name,
                "created_at": "2026-12-17T14:00:00+05:00",
                "responded_at": "2026-12-17T14:40:00+05:00",
                "resolved_at": None,
                "paused_total": 0.0,
                "paused_at": "2026-12-17T16:00:00+05:00",
                "waiting_question": "Room 305 was locked during our visit at 16:00; please reply with when the room key is available tomorrow.",
            },
            # 5. P3 (Low x High) - PC Lenovo ThinkStation - Resolved within 24h SLA (2h 30m)
            {
                "number": "TO-2026-0005",
                "client_name": "Miras Bekzhanov",
                "client_email": "m.bekzhanov@apec.edu.kz",
                "pavilion": "Pavilion 10",
                "room": "202",
                "category": "pc",
                "description": "Instructor Lenovo ThinkStation workstation in Lab 202 shows no DisplayPort signal on the dual Lenovo monitor right as lab work starts.",
                "impact": "low",
                "urgency": "high",
                "status": "Resolved",
                "assigned_to": t2_id,
                "assigned_name": t2_name,
                "created_at": "2026-12-17T09:20:00+05:00",
                "responded_at": "2026-12-17T09:45:00+05:00",
                "resolved_at": "2026-12-17T11:50:00+05:00",
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "Replaced damaged DisplayPort cable on the Lenovo ThinkStation graphics output and verified native monitor resolution.",
            },
            # 6. P3 (Medium x Medium) - AC / Other - Closed (Resolved in 3h 10m & confirmed by client)
            {
                "number": "TO-2026-0006",
                "client_name": "Gulnar Serikova",
                "client_email": "g.serikova@apec.edu.kz",
                "pavilion": "Pavilion 9",
                "room": "312",
                "category": "other",
                "description": "Wall air conditioning unit drips condensation water near the front equipment desk and makes loud vibration noise.",
                "impact": "medium",
                "urgency": "medium",
                "status": "Closed",
                "assigned_to": t1_id,
                "assigned_name": t1_name,
                "created_at": "2026-12-15T13:40:00+05:00",
                "responded_at": "2026-12-15T14:20:00+05:00",
                "resolved_at": "2026-12-15T16:50:00+05:00",
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "Cleared blocked drainage hose on the air conditioning unit and tightened mounting bracket.",
            },
            # 7. P3 (High x Low) - Network - BREACHED! (Created Mon 14 Dec 10:00, skips Wed 16 Dec Holiday, due Thu 17 Dec 15:20 -> Overdue on Fri 18 Dec 10:30)
            {
                "number": "TO-2026-0007",
                "client_name": "Yerlan Mukashev",
                "client_email": "y.mukashev@apec.edu.kz",
                "pavilion": "Pavilion 10",
                "room": "108",
                "category": "network",
                "description": "Secondary wireless access point in Pavilion 10 first-floor corridor intermittently drops student connections when multiple rooms are full.",
                "impact": "high",
                "urgency": "low",
                "status": "In progress",
                "assigned_to": t2_id,
                "assigned_name": t2_name,
                "tech_email": t2_email,
                "created_at": "2026-12-14T10:00:00+05:00",
                "responded_at": "2026-12-14T11:10:00+05:00",
                "resolved_at": None,
                "paused_total": 0.0,
                "paused_at": None,
                "is_seed_breached": True,
            },
            # 8. P4 (Low x Low) - Printer - Resolved within 40h SLA (2h 00m)
            {
                "number": "TO-2026-0008",
                "client_name": "Aigerim Dosova",
                "client_email": "a.dosova@apec.edu.kz",
                "pavilion": "Pavilion 9",
                "room": "104",
                "category": "printer",
                "description": "Shared office multifunction printer leaves vertical toner streaks on double-sided printouts; spare printer is available meanwhile.",
                "impact": "low",
                "urgency": "low",
                "status": "Resolved",
                "assigned_to": t1_id,
                "assigned_name": t1_name,
                "created_at": "2026-12-17T09:30:00+05:00",
                "responded_at": "2026-12-17T10:30:00+05:00",
                "resolved_at": "2026-12-17T11:30:00+05:00",
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "Replaced worn imaging drum cartridge and ran printer calibration page.",
            },
            # 9. P4 (Low x Medium) - PC Lenovo ThinkStation - Resolved within 40h SLA (1h 15m)
            {
                "number": "TO-2026-0009",
                "client_name": "Timur Aliyev",
                "client_email": "t.aliyev@apec.edu.kz",
                "pavilion": "Pavilion 10",
                "room": "301",
                "category": "pc",
                "description": "Workstation 14 Lenovo ThinkStation in Lab 301 has a faulty front USB headset port; other workstations are free for students.",
                "impact": "low",
                "urgency": "medium",
                "status": "Closed",
                "assigned_to": t2_id,
                "assigned_name": t2_name,
                "created_at": "2026-12-17T13:45:00+05:00",
                "responded_at": "2026-12-17T14:15:00+05:00",
                "resolved_at": "2026-12-17T15:00:00+05:00",
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "Reconnected loose internal front-panel header cable on the Lenovo ThinkStation motherboard.",
            },
            # 10. P4 (Medium x Low) - Projector - New (just submitted on Friday morning, within SLA)
            {
                "number": "TO-2026-0010",
                "client_name": "Zhanar Omarova",
                "client_email": "z.omarova@apec.edu.kz",
                "pavilion": "Pavilion 10",
                "room": "214",
                "category": "projector",
                "description": "Remote control batteries and HDMI wall faceplate label in Classroom 214 need replacement before next week's presentations.",
                "impact": "medium",
                "urgency": "low",
                "status": "New",
                "assigned_to": None,
                "assigned_name": "",
                "created_at": "2026-12-18T10:05:00+05:00",
                "responded_at": None,
                "resolved_at": None,
                "paused_total": 0.0,
                "paused_at": None,
                "resolution_note": "",
            },
        ]

        for sp in specs:
            loc_id, loc_name, loc_crit = _find_location_id(conn, sp["pavilion"], sp["room"])
            prio, prio_reason = sla_engine.calculate_priority(
                impact=sp["impact"],
                urgency=sp["urgency"],
                is_critical_location=loc_crit,
                config=cfg,
                location_name=loc_name,
            )
            resp_due, res_due = sla_engine.compute_initial_deadlines(
                sp["created_at"], prio, cfg
            )

            is_breached_seed = 1 if sp.get("is_seed_breached") else 0

            cur = conn.execute(
                """
                INSERT INTO tickets (
                    number, client_name, client_email, location_id, category,
                    description, impact, urgency, priority, priority_reason,
                    status, assigned_to, created_at, response_due, resolution_due,
                    responded_at, resolved_at, paused_total, paused_at,
                    sla_75_notified, sla_breach_notified
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sp["number"],
                    sp["client_name"],
                    sp["client_email"],
                    loc_id,
                    sp["category"],
                    sp["description"],
                    sp["impact"],
                    sp["urgency"],
                    prio,
                    prio_reason,
                    sp["status"],
                    sp["assigned_to"],
                    sp["created_at"],
                    resp_due.isoformat(timespec="seconds"),
                    res_due.isoformat(timespec="seconds"),
                    sp["responded_at"],
                    sp["resolved_at"],
                    sp["paused_total"],
                    sp["paused_at"],
                    is_breached_seed,
                    is_breached_seed,
                ),
            )
            tid = int(cur.lastrowid)

            # Event + Notification 1: Ticket Created
            db.add_event(
                conn,
                tid,
                sp["created_at"],
                "created",
                f"Request submitted by {sp['client_name']} ({prio}: {prio_reason}).",
            )
            expected_words = sla_engine.format_plain_datetime(res_due, cfg, "en")
            status_url = f"http://127.0.0.1:5000/status?number={sp['number']}&email={sp['client_email']}"
            notifier.send_and_log_notification(
                conn=conn,
                ticket_id=tid,
                event_time=sp["created_at"],
                template_key="ticket_created",
                recipients=[sp["client_email"]],
                context={
                    "client_name": sp["client_name"],
                    "ticket_number": sp["number"],
                    "location_name": loc_name,
                    "priority_words": cfg["sla_targets"][prio]["plain_label"],
                    "expected_fix_words": expected_words,
                    "status_url": status_url,
                },
                config=cfg,
                deliver_smtp=deliver_smtp,
            )

            # Event + Notification 2: Assigned / Started
            if sp["responded_at"] and sp["assigned_name"]:
                db.add_event(
                    conn,
                    tid,
                    sp["responded_at"],
                    "assigned",
                    f"Assigned to {sp['assigned_name']}; status moved to 'In progress'.",
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=tid,
                    event_time=sp["responded_at"],
                    template_key="technician_assigned",
                    recipients=[sp["client_email"]],
                    context={
                        "client_name": sp["client_name"],
                        "technician_name": sp["assigned_name"],
                        "ticket_number": sp["number"],
                        "started_words": sla_engine.format_plain_datetime(
                            sp["responded_at"], cfg, "en"
                        ),
                        "expected_fix_words": expected_words,
                        "status_url": status_url,
                    },
                    config=cfg,
                    deliver_smtp=deliver_smtp,
                )

            # Event + Notification 3: Waiting for client (Paused)
            if sp["status"] == "Waiting for client" and sp["paused_at"]:
                q_text = sp.get("waiting_question", "Please confirm access to the room")
                db.add_event(
                    conn,
                    tid,
                    sp["paused_at"],
                    "waiting",
                    f"Status changed to 'Waiting for client' (Timer paused): {q_text}",
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=tid,
                    event_time=sp["paused_at"],
                    template_key="waiting_for_client",
                    recipients=[sp["client_email"]],
                    context={
                        "client_name": sp["client_name"],
                        "ticket_number": sp["number"],
                        "location_name": loc_name,
                        "needed_from_client": q_text,
                        "status_url": status_url,
                    },
                    config=cfg,
                    deliver_smtp=deliver_smtp,
                )

            # Event + Notification 4: Seed Breached Ticket (75% warning + 100% breach escalation)
            if sp.get("is_seed_breached"):
                warn_time = "2026-12-17T09:20:00+05:00"
                breach_time = "2026-12-17T15:25:00+05:00"
                db.add_event(
                    conn,
                    tid,
                    warn_time,
                    "sla_warning",
                    "Promised repair time reached 75 percent; warning sent to specialist.",
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=tid,
                    event_time=warn_time,
                    template_key="sla_warning_75",
                    recipients=[sp["tech_email"]],
                    context={
                        "ticket_number": sp["number"],
                        "location_name": loc_name,
                        "time_left_words": "5 hours and 20 minutes",
                        "expected_fix_words": expected_words,
                    },
                    config=cfg,
                    deliver_smtp=deliver_smtp,
                )
                db.add_event(
                    conn,
                    tid,
                    breach_time,
                    "sla_breached",
                    "Promised deadline missed; escalated to specialist and service manager.",
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=tid,
                    event_time=breach_time,
                    template_key="sla_breached",
                    recipients=[sp["tech_email"], mgr_email],
                    context={
                        "ticket_number": sp["number"],
                        "location_name": loc_name,
                        "expected_fix_words": expected_words,
                        "overdue_words": "5 minutes",
                    },
                    config=cfg,
                    deliver_smtp=deliver_smtp,
                )

            # Event + Notification 5: Resolved / Closed
            if sp["resolved_at"]:
                db.add_event(
                    conn,
                    tid,
                    sp["resolved_at"],
                    "resolved",
                    f"Resolved: {sp['resolution_note']}",
                )
                notifier.send_and_log_notification(
                    conn=conn,
                    ticket_id=tid,
                    event_time=sp["resolved_at"],
                    template_key="resolved",
                    recipients=[sp["client_email"]],
                    context={
                        "client_name": sp["client_name"],
                        "ticket_number": sp["number"],
                        "location_name": loc_name,
                        "resolution_note": sp["resolution_note"],
                        "confirm_or_reopen_url": f"{status_url}#confirm-section",
                    },
                    config=cfg,
                    deliver_smtp=deliver_smtp,
                )
                if sp["status"] == "Closed":
                    db.add_event(
                        conn,
                        tid,
                        sp["resolved_at"],
                        "closed",
                        "Client confirmed that the repair works properly; request closed.",
                    )

        conn.commit()

    return anchor_dt


if __name__ == "__main__":
    anchor = seed_demo_data(deliver_smtp=True, reset_existing=True)
    print(f"Seeded 10 APEC PetroTechnic demo tickets successfully (Reference clock: {anchor.isoformat()}).")
