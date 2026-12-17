"""
Reset the SQLite maintenance database to a clean empty state (or optionally re-seed).

Usage:
    python reset_db.py          # Wipes tickets, events, notifications (keeps configured rooms & staff)
    python reset_db.py --seed   # Wipes and reloads the 10 APEC demo tickets
"""

from __future__ import annotations

import sys

import db
import seed
import sla_engine


def reset_database(reseed: bool = False) -> None:
    cfg = sla_engine.load_config()
    db_path = db.get_db_path()
    with db.get_connection(db_path) as conn:
        db.init_schema(conn)
        conn.executescript(
            """
            DELETE FROM notifications;
            DELETE FROM events;
            DELETE FROM tickets;
            DELETE FROM locations;
            DELETE FROM users;
            DELETE FROM sqlite_sequence;
            """
        )
        conn.commit()
        db.sync_reference_data(conn, cfg)

    if reseed:
        seed.seed_demo_data(db_path=db_path, config=cfg, deliver_smtp=False, reset_existing=False)
        print("Database reset and re-seeded with 10 APEC demo tickets.")
    else:
        print("Database reset cleanly (rooms for Pavilions 9 & 10 and staff placeholders synced).")


if __name__ == "__main__":
    reset_database(reseed="--seed" in sys.argv)
