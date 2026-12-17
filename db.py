"""
SQLite data-access layer with parameterized SQL queries and input sanitization.
"""

from __future__ import annotations

import html
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "maintenance.db"
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def get_db_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        return Path(custom_path)
    env_path = os.environ.get("MAINTENANCE_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = get_db_path(db_path)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def sanitize_text(value: str | None) -> str:
    """
    Strip control characters, normalize surrounding whitespace, and escape HTML tags
    so stored strings cannot inject scripts when rendered in any client or log view.
    """
    if value is None:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value)).strip()
    return html.escape(cleaned, quote=False)


def validate_ticket_input(
    data: dict[str, Any],
    valid_location_ids: set[int],
    valid_categories: set[str],
) -> tuple[dict[str, Any], list[str]]:
    """
    Server-side validation matching FR1 rules:
    - Name: required, 2-60 chars
    - Email: required, valid format
    - Location: existing location_id
    - Equipment category: valid dropdown option
    - Description: required, 10-500 chars
    - Impact: low / medium / high
    - Urgency: high / medium / low
    """
    errors: list[str] = []

    raw_name = (data.get("client_name") or "").strip()
    raw_email = (data.get("client_email") or "").strip()
    raw_desc = (data.get("description") or "").strip()
    raw_cat = (data.get("category") or "").strip().lower()
    raw_impact = (data.get("impact") or "").strip().lower()
    raw_urgency = (data.get("urgency") or "").strip().lower()

    if len(raw_name) < 2 or len(raw_name) > 60:
        errors.append("Name is required and must be between 2 and 60 characters.")

    if not raw_email or len(raw_email) > 120 or not EMAIL_REGEX.match(raw_email):
        errors.append("A valid email address is required.")

    try:
        loc_id = int(data.get("location_id", 0))
        if loc_id not in valid_location_ids:
            errors.append("Please select a valid college room.")
    except (TypeError, ValueError):
        loc_id = 0
        errors.append("Please select a valid college room.")

    if raw_cat not in valid_categories:
        errors.append("Please select a valid equipment category.")

    if len(raw_desc) < 10 or len(raw_desc) > 500:
        errors.append("Description is required and must be between 10 and 500 characters.")

    if raw_impact not in ("low", "medium", "high"):
        errors.append("Please select how many people are affected (impact).")

    if raw_urgency not in ("low", "medium", "high"):
        errors.append("Please select how urgently the fix is needed (urgency).")

    cleaned = {
        "client_name": sanitize_text(raw_name),
        "client_email": raw_email.lower(),
        "location_id": loc_id,
        "category": raw_cat,
        "description": sanitize_text(raw_desc),
        "impact": raw_impact,
        "urgency": raw_urgency,
    }
    return cleaned, errors


def init_schema(conn: sqlite3.Connection) -> None:
    """Create all 5 specification tables if they do not exist."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            type TEXT NOT NULL,
            critical INTEGER NOT NULL DEFAULT 0,
            pavilion TEXT NOT NULL DEFAULT '',
            floor INTEGER NOT NULL DEFAULT 1,
            room_code TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            number TEXT NOT NULL UNIQUE,
            client_name TEXT NOT NULL,
            client_email TEXT NOT NULL,
            location_id INTEGER NOT NULL REFERENCES locations(id),
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            impact TEXT NOT NULL,
            urgency TEXT NOT NULL,
            priority TEXT NOT NULL,
            priority_reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'New',
            assigned_to INTEGER REFERENCES users(id),
            created_at TEXT NOT NULL,
            response_due TEXT NOT NULL,
            resolution_due TEXT NOT NULL,
            responded_at TEXT,
            resolved_at TEXT,
            paused_total REAL NOT NULL DEFAULT 0,
            paused_at TEXT,
            sla_75_notified INTEGER NOT NULL DEFAULT 0,
            sla_breach_notified INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
            time TEXT NOT NULL,
            type TEXT NOT NULL,
            text TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
            time TEXT NOT NULL,
            recipient TEXT NOT NULL,
            channel TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL
        );
        """
    )
    conn.commit()


def sync_reference_data(conn: sqlite3.Connection, config: dict[str, Any]) -> None:
    """
    Populate locations from the separate Pavilion 9 and Pavilion 10 config lists,
    and populate placeholder staff/client accounts from config.
    """
    pavilions = config.get("pavilions", {})
    for pavilion_name, rooms in pavilions.items():
        for r in rooms:
            room_code = str(r["room"])
            floor = int(r.get("floor", 1))
            room_type = str(r.get("type", "Classroom"))
            critical = 1 if r.get("critical", False) else 0
            # Clean, abbreviation-free display name for dropdowns and plain-language emails
            clean_type = room_type.replace(" (ThinkStation)", "")
            full_name = f"{pavilion_name}, Room {room_code} ({clean_type})"
            conn.execute(
                """
                INSERT INTO locations (name, type, critical, pavilion, floor, room_code)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    type = excluded.type,
                    critical = excluded.critical,
                    pavilion = excluded.pavilion,
                    floor = excluded.floor,
                    room_code = excluded.room_code
                """,
                (full_name, room_type, critical, pavilion_name, floor, room_code),
            )

    for staff in config.get("staff_placeholders", []):
        conn.execute(
            """
            INSERT INTO users (name, role, email)
            VALUES (?, ?, ?)
            ON CONFLICT(email) DO UPDATE SET
                name = excluded.name,
                role = excluded.role
            """,
            (staff["name"], staff["role"], staff["email"]),
        )
    conn.commit()


def generate_next_ticket_number(
    conn: sqlite3.Connection,
    year: int = 2026,
    prefix: str = "TO",
) -> str:
    pattern = f"{prefix}-{year}-%"
    row = conn.execute(
        "SELECT number FROM tickets WHERE number LIKE ? ORDER BY id DESC LIMIT 1",
        (pattern,),
    ).fetchone()
    if not row:
        seq = 1
    else:
        try:
            seq = int(row["number"].split("-")[-1]) + 1
        except ValueError:
            seq = 1
    return f"{prefix}-{year}-{seq:04d}"


def add_event(
    conn: sqlite3.Connection,
    ticket_id: int,
    event_time: str,
    event_type: str,
    text: str,
) -> None:
    conn.execute(
        "INSERT INTO events (ticket_id, time, type, text) VALUES (?, ?, ?, ?)",
        (ticket_id, event_time, event_type, sanitize_text(text)),
    )
