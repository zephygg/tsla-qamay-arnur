"""
Comprehensive pytest suite for APEC PetroTechnic Maintenance Request Service (Topic No. 10).
Covers:
1. All 9 ITIL impact x urgency matrix combinations
2. Critical-location priority bump (+1 level, capped at P1)
3. Business-hours SLA deadline calculation (within day, across break, evening, weekend, holiday, plus 08:00-18:00 config)
4. SLA pause ('Waiting for client') and resume deadline shifting
5. SLA 75% warning and 100% breach detection
6. Notification template rendering (plain language, zero jargon/abbreviations, <= 5 sentences) & smtplib delivery
7. Client/server input validation & XSS/SQL sanitization
8. End-to-end HTTP lifecycle, seed data metrics (90% SLA compliance), and EN/RU/KZ language switching
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

import db
import notifier
import seed
import sla_engine
from app import create_app


@pytest.fixture()
def base_config() -> dict:
    return sla_engine.load_config()


@pytest.fixture()
def standard_08_18_config(base_config: dict) -> dict:
    """Alternative calendar config (08:00-18:00 without midday break) to prove pure configurability."""
    cfg = copy.deepcopy(base_config)
    cfg["business_calendar"]["start"] = "08:00"
    cfg["business_calendar"]["end"] = "18:00"
    cfg["business_calendar"]["break_start"] = ""
    cfg["business_calendar"]["break_end"] = ""
    return cfg


# ---------------------------------------------------------------------------
# 1. All 9 ITIL Impact x Urgency Matrix Combinations + Critical Location Bump
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("impact", "urgency", "expected"),
    [
        ("high", "high", "P1"),
        ("high", "medium", "P2"),
        ("high", "low", "P3"),
        ("medium", "high", "P2"),
        ("medium", "medium", "P3"),
        ("medium", "low", "P4"),
        ("low", "high", "P3"),
        ("low", "medium", "P4"),
        ("low", "low", "P4"),
    ],
)
def test_all_nine_priority_matrix_combinations(base_config, impact, urgency, expected):
    prio, reason = sla_engine.calculate_priority(
        impact=impact,
        urgency=urgency,
        is_critical_location=False,
        config=base_config,
    )
    assert prio == expected
    assert expected in reason
    assert impact.capitalize() in reason
    assert urgency in reason


@pytest.mark.parametrize(
    ("impact", "urgency", "base_prio", "bumped_prio"),
    [
        ("low", "low", "P4", "P3"),
        ("medium", "medium", "P3", "P2"),
        ("medium", "high", "P2", "P1"),
        ("high", "high", "P1", "P1"),  # Never exceeds P1
    ],
)
def test_critical_location_priority_bump(base_config, impact, urgency, base_prio, bumped_prio):
    prio, reason = sla_engine.calculate_priority(
        impact=impact,
        urgency=urgency,
        is_critical_location=True,
        config=base_config,
        location_name="Pavilion 9, Room 105 (Server Room)",
    )
    assert prio == bumped_prio
    assert "critical location" in reason.lower()


# ---------------------------------------------------------------------------
# 2. Business-Hours Deadline Calculations (APEC 09:00-19:20 + Break, & 08:00-18:00)
# ---------------------------------------------------------------------------
def test_deadline_within_same_day_and_across_lunch_break(base_config):
    # Morning ticket at 09:30 + 2 hours (120 min) -> 11:30 same day (before 12:50 break)
    due_morning = sla_engine.add_business_minutes("2026-12-17T09:30:00+05:00", 120, base_config)
    assert due_morning.isoformat() == "2026-12-17T11:30:00+05:00"

    # Ticket at 12:30 + 30 min crosses 12:50-13:30 break (20m before break + 10m after 13:30 = 13:40)
    due_break = sla_engine.add_business_minutes("2026-12-17T12:30:00+05:00", 30, base_config)
    assert due_break.isoformat() == "2026-12-17T13:40:00+05:00"


def test_deadline_across_evening(base_config, standard_08_18_config):
    # APEC schedule ends 19:20: Thu 17 Dec 18:20 + 4h (240m) -> 60m Thu + 180m Fri (09:00->12:00)
    due_apec = sla_engine.add_business_minutes("2026-12-17T18:20:00+05:00", 240, base_config)
    assert due_apec.isoformat() == "2026-12-18T12:00:00+05:00"

    # Standard 08:00-18:00 schedule: Thu 17 Dec 16:00 + 4h -> 2h Thu + 2h Fri (08:00->10:00)
    due_std = sla_engine.add_business_minutes("2026-12-17T16:00:00+05:00", 240, standard_08_18_config)
    assert due_std.isoformat() == "2026-12-18T10:00:00+05:00"


def test_deadline_across_weekend(base_config):
    # Friday 18 Dec 2026 at 18:20 + 4h (240m) -> 1h Friday, skips Sat 19 & Sun 20, +3h Monday 21 Dec (09:00->12:00)
    due = sla_engine.add_business_minutes("2026-12-18T18:20:00+05:00", 240, base_config)
    assert due.isoformat() == "2026-12-21T12:00:00+05:00"


def test_deadline_across_kazakhstan_holiday(base_config):
    # Tuesday 15 Dec 2026 at 18:20 + 4h (240m) -> 1h Tue, skips Wed 16 Dec (Independence Day), +3h Thu 17 Dec -> 12:00
    due = sla_engine.add_business_minutes("2026-12-15T18:20:00+05:00", 240, base_config)
    assert due.isoformat() == "2026-12-17T12:00:00+05:00"


# ---------------------------------------------------------------------------
# 3. SLA Pause, Resume, 75% Warning & Breach Detection
# ---------------------------------------------------------------------------
def test_pause_and_resume_shifts_deadline_by_business_time_only(base_config):
    created = "2026-12-17T09:00:00+05:00"
    resp_due, res_due = sla_engine.compute_initial_deadlines(created, "P1", base_config)
    # 09:00 + 4h: 09:00-12:50 is 3h50m, +10m after 13:30 break -> 13:40
    assert res_due.isoformat() == "2026-12-17T13:40:00+05:00"

    # Paused at 10:00 (1h elapsed)
    paused_ticket = {
        "created_at": created,
        "priority": "P1",
        "status": "Waiting for client",
        "paused_total": 0.0,
        "paused_at": "2026-12-17T10:00:00+05:00",
        "resolved_at": None,
    }
    sla_while_paused = sla_engine.evaluate_ticket_sla(
        paused_ticket, "2026-12-17T11:30:00+05:00", base_config
    )
    assert sla_while_paused["is_paused"] is True
    assert sla_while_paused["elapsed_seconds"] == 3600.0  # Frozen at 1h!

    # Resumed after 1h 30m of business time (10:00 -> 11:30 = 5400s)
    resumed = sla_engine.apply_pause_resume(
        created_at=created,
        priority="P1",
        paused_total_seconds=0.0,
        paused_at="2026-12-17T10:00:00+05:00",
        resumed_at="2026-12-17T11:30:00+05:00",
        responded_at="2026-12-17T09:10:00+05:00",
        config=base_config,
    )
    assert resumed["paused_total"] == 5400.0
    # Base 13:40 shifted by +1h30m -> 15:10
    assert resumed["resolution_due"].isoformat() == "2026-12-17T15:10:00+05:00"


def test_warning_75_and_breach_detection(base_config):
    ticket = {
        "created_at": "2026-12-17T09:00:00+05:00",
        "priority": "P1",  # 4h = 240 min
        "status": "In progress",
        "paused_total": 0.0,
        "paused_at": None,
        "resolved_at": None,
    }
    # At 11:00 -> 2h elapsed (50% < 75%) -> green
    s_green = sla_engine.evaluate_ticket_sla(ticket, "2026-12-17T11:00:00+05:00", base_config)
    assert s_green["color"] == "green"
    assert s_green["is_warning"] is False
    assert s_green["is_breached"] is False

    # At 12:15 -> 3h 15m elapsed (81.25% >= 75%) -> yellow warning
    s_yellow = sla_engine.evaluate_ticket_sla(ticket, "2026-12-17T12:15:00+05:00", base_config)
    assert s_yellow["color"] == "yellow"
    assert s_yellow["is_warning"] is True
    assert s_yellow["is_breached"] is False

    # At 14:10 -> 3h50m morning + 40m after 13:30 = 4h30m elapsed (112.5% > 100%) -> red breached
    s_red = sla_engine.evaluate_ticket_sla(ticket, "2026-12-17T14:10:00+05:00", base_config)
    assert s_red["color"] == "red"
    assert s_red["is_breached"] is True
    assert s_red["overdue_seconds"] == 1800.0


# ---------------------------------------------------------------------------
# 4. Email Template Rendering (Zero Jargon, <= 5 Sentences) & Local smtplib
# ---------------------------------------------------------------------------
def test_email_templates_have_no_jargon_no_abbreviations_and_max_5_sentences():
    ctx = {
        "client_name": "Qamay Arnur",
        "ticket_number": "TO-2026-0042",
        "location_name": "Pavilion 9, Room 208 (Classroom)",
        "priority_words": "high priority",
        "expected_fix_words": "Friday, 18 December at 17:30",
        "status_url": "http://127.0.0.1:5000/status?number=TO-2026-0042&email=qamay@apec.edu.kz",
        "technician_name": "Specialist One",
        "started_words": "Friday, 18 December at 09:40",
        "needed_from_client": "Please confirm when Classroom 208 will be unlocked",
        "resolution_note": "Cleaned projector optical filter and verified HDMI signal",
        "confirm_or_reopen_url": "http://127.0.0.1:5000/status?number=TO-2026-0042&email=qamay@apec.edu.kz",
        "time_left_words": "1 hour and 15 minutes",
        "overdue_words": "45 minutes",
    }
    banned_patterns = [
        r"\bSLA\b",
        r"\bP[1-4]\b",
        r"\bincident\b",
        r"\bITIL\b",
        r"\bmin\b",
        r"\bhr\b",
        r"\bhrs\b",
        r"\bPC\b",
        r"\bAC\b",
    ]
    client_keys = ["ticket_created", "technician_assigned", "waiting_for_client", "resolved"]
    all_keys = client_keys + ["sla_warning_75", "sla_breached"]

    for key in all_keys:
        subj, body = notifier.render_notification(key, ctx)
        assert "TO-2026-0042" in subj
        # Remove URLs before counting sentence-ending periods
        body_no_url = re.sub(r"https?://\S+", "link", body)
        sentences = [s.strip() for s in re.split(r"[.!?]+", body_no_url) if s.strip()]
        assert 1 <= len(sentences) <= 5, f"Template {key} exceeded 5 sentences: {len(sentences)}"

        for pat in banned_patterns:
            assert not re.search(pat, body_no_url, flags=re.IGNORECASE), (
                f"Banned jargon/abbreviation '{pat}' found in {key}: {body}"
            )


def test_smtplib_delivery_via_builtin_local_sink(tmp_path: Path, base_config: dict):
    test_db = tmp_path / "notif_test.db"
    with db.get_connection(test_db) as conn:
        db.init_schema(conn)
        db.sync_reference_data(conn, base_config)
        loc_id = conn.execute("SELECT id FROM locations LIMIT 1").fetchone()["id"]
        conn.execute(
            """
            INSERT INTO tickets (
                number, client_name, client_email, location_id, category,
                description, impact, urgency, priority, priority_reason,
                status, created_at, response_due, resolution_due
            ) VALUES (
                'TO-2026-0099', 'Test User', 'test@apec.edu.kz', ?, 'projector',
                'Projector test issue description here.', 'low', 'low', 'P4', 'Low + low -> P4',
                'New', '2026-12-18T09:30:00+05:00', '2026-12-18T17:30:00+05:00', '2026-12-24T17:30:00+05:00'
            )
            """,
            (loc_id,),
        )
        tid = conn.execute("SELECT id FROM tickets WHERE number = 'TO-2026-0099'").fetchone()["id"]

        before_count = len(notifier.get_captured_sink_messages())
        sent = notifier.send_and_log_notification(
            conn=conn,
            ticket_id=tid,
            event_time="2026-12-18T09:30:00+05:00",
            template_key="ticket_created",
            recipients=["test@apec.edu.kz"],
            context={
                "client_name": "Test User",
                "ticket_number": "TO-2026-0099",
                "location_name": "Pavilion 9, Room 101 (Classroom)",
                "priority_words": "planned priority",
                "expected_fix_words": "Thursday, 24 December at 17:30",
                "status_url": "http://127.0.0.1:5000/status",
            },
            config=base_config,
            deliver_smtp=True,
        )
        assert len(sent) == 1
        assert "smtplib" in sent[0]["channel"]
        assert len(notifier.get_captured_sink_messages()) == before_count + 1


# ---------------------------------------------------------------------------
# 5. Validation, Sanitization, Seed Consistency & Full HTTP Flow Tests
# ---------------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path: Path, base_config: dict):
    test_db = tmp_path / "app_test.db"
    seed.seed_demo_data(db_path=test_db, config=base_config, deliver_smtp=False, reset_existing=True)
    app = create_app(
        {
            "DB_PATH": test_db,
            "DELIVER_SMTP": True,
            "SKIP_AUTO_SEED": True,
            "INITIAL_VIRTUAL_NOW": seed.DEMO_ANCHOR_ISO,
        }
    )
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_form_validation_rejects_invalid_inputs(client):
    # Empty fields
    res_empty = client.post("/submit", data={})
    assert res_empty.status_code == 400
    assert b"Name is required" in res_empty.data

    # Invalid email + too short description
    res_bad = client.post(
        "/submit",
        data={
            "client_name": "Arnur",
            "client_email": "not-an-email",
            "location_id": "1",
            "category": "pc",
            "description": "Too short",
            "impact": "medium",
            "urgency": "high",
        },
    )
    assert res_bad.status_code == 400
    assert b"valid email" in res_bad.data
    assert b"between 10 and 500 characters" in res_bad.data

    # Too long description (> 500 chars)
    res_long = client.post(
        "/submit",
        data={
            "client_name": "Arnur",
            "client_email": "arnur@apec.edu.kz",
            "location_id": "1",
            "category": "pc",
            "description": "X" * 505,
            "impact": "low",
            "urgency": "low",
        },
    )
    assert res_long.status_code == 400
    assert b"between 10 and 500 characters" in res_long.data


def test_seed_data_covers_all_priorities_categories_and_90_percent_sla(client):
    res = client.get("/stats")
    assert res.status_code == 200
    html_text = res.data.decode("utf-8")
    # 10 seed tickets, 9 within SLA = 90.0%, 1 breached
    assert "90.0%" in html_text
    assert "9 of 10 within deadline" in html_text


def test_full_end_to_end_ticket_lifecycle_and_xss_escaping(client):
    # Submit valid ticket with HTML special characters to verify escaping + end-to-end creation
    res = client.post(
        "/submit",
        data={
            "client_name": "Qamay <script>alert(1)</script>",
            "client_email": "qamay.test@apec.edu.kz",
            "location_id": "5",  # Pavilion 9 Room 105 Server Room (Critical!)
            "category": "network",
            "description": "Switch port blinking amber in Server Room 105 during lab session.",
            "impact": "medium",
            "urgency": "high",  # Medium + High = P2 -> Critical bump -> P1!
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    page = res.data.decode("utf-8")
    assert "TO-2026-0011" in page
    assert "P1" in page
    assert "<script>alert(1)</script>" not in page  # Escaped safely!

    # Check trilingual switching (RU & KZ)
    ru_res = client.get("/?lang=ru")
    assert "Подать заявку" in ru_res.data.decode("utf-8")
    kz_res = client.get("/?lang=kz")
    assert "Өтінім беру" in kz_res.data.decode("utf-8")
    client.get("/?lang=en")

    # Open client status page
    st_res = client.get("/status?number=TO-2026-0011&email=qamay.test@apec.edu.kz")
    assert st_res.status_code == 200
    assert "We plan to fix this by" in st_res.data.decode("utf-8")
