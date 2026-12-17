"""
Email notification service using Python's standard smtplib plus an offline local TCP SMTP sink
and SQLite notification log persistence.
"""

from __future__ import annotations

import json
import os
import smtplib
import socket
import socketserver
import sqlite3
import threading
from email.message import EmailMessage
from pathlib import Path
from typing import Any

TEMPLATES_PATH = Path(__file__).resolve().parent / "notification_templates.json"


def load_notification_templates(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else TEMPLATES_PATH
    with target.open("r", encoding="utf-8") as f:
        return json.load(f)


class _SmtpSinkHandler(socketserver.StreamRequestHandler):
    """Minimal RFC 5321 local SMTP receiver so smtplib works 100% offline without external setup."""

    def handle(self) -> None:
        try:
            self.wfile.write(b"220 localhost APEC-Local-SMTP-Sink ESMTP ready\r\n")
            in_data = False
            lines: list[str] = []
            while True:
                raw = self.rfile.readline(65536)
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace")
                if in_data:
                    if line in (".\r\n", ".\n"):
                        in_data = False
                        self.server.captured_messages.append("".join(lines))  # type: ignore[attr-defined]
                        lines = []
                        self.wfile.write(b"250 2.0.0 Message accepted for local inbox\r\n")
                    else:
                        lines.append(line)
                    continue

                upper = line.strip().upper()
                if upper.startswith("EHLO") or upper.startswith("HELO"):
                    self.wfile.write(b"250-localhost Hello\r\n250 8BITMIME\r\n")
                elif upper.startswith("MAIL FROM"):
                    self.wfile.write(b"250 2.1.0 Sender OK\r\n")
                elif upper.startswith("RCPT TO"):
                    self.wfile.write(b"250 2.1.5 Recipient OK\r\n")
                elif upper == "DATA":
                    in_data = True
                    self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                elif upper == "RSET":
                    lines = []
                    self.wfile.write(b"250 2.0.0 Reset OK\r\n")
                elif upper == "NOOP":
                    self.wfile.write(b"250 2.0.0 OK\r\n")
                elif upper == "QUIT":
                    self.wfile.write(b"221 2.0.0 Bye\r\n")
                    break
                else:
                    self.wfile.write(b"250 2.0.0 OK\r\n")
        except OSError:
            pass


class _ReusableTcpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type):
        super().__init__(server_address, handler_cls)
        self.captured_messages: list[str] = []


_SINK_LOCK = threading.Lock()
_SINK_SERVER: _ReusableTcpServer | None = None
_SINK_PORT: int | None = None


def ensure_local_smtp_sink(preferred_port: int = 10255) -> tuple[str, int]:
    """
    Ensure a local TCP SMTP sink is listening on 127.0.0.1 so smtplib performs
    real network SMTP delivery even on an offline demo laptop without Mailpit running.
    """
    global _SINK_SERVER, _SINK_PORT
    with _SINK_LOCK:
        if _SINK_SERVER is not None and _SINK_PORT is not None:
            return "127.0.0.1", _SINK_PORT

        # Check if an external Mailpit/SMTP listener is already bound on preferred_port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", preferred_port)) == 0:
                _SINK_PORT = preferred_port
                return "127.0.0.1", preferred_port

        try:
            srv = _ReusableTcpServer(("127.0.0.1", preferred_port), _SmtpSinkHandler)
            port = preferred_port
        except OSError:
            srv = _ReusableTcpServer(("127.0.0.1", 0), _SmtpSinkHandler)
            port = srv.server_address[1]

        thread = threading.Thread(target=srv.serve_forever, name="local-smtp-sink", daemon=True)
        thread.start()
        _SINK_SERVER = srv
        _SINK_PORT = port
        return "127.0.0.1", port


def get_captured_sink_messages() -> list[str]:
    if _SINK_SERVER is None:
        return []
    return list(_SINK_SERVER.captured_messages)


def render_notification(
    template_key: str,
    context: dict[str, Any],
    templates: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Render (subject, body) from notification_templates.json."""
    tpls = templates or load_notification_templates()
    if template_key not in tpls:
        raise KeyError(f"Unknown notification template '{template_key}'.")
    tpl = tpls[template_key]
    subject = tpl["subject"].format(**context)
    body = tpl["body"].format(**context)
    return subject, body


def send_and_log_notification(
    conn: sqlite3.Connection,
    ticket_id: int,
    event_time: str,
    template_key: str,
    recipients: list[str],
    context: dict[str, Any],
    config: dict[str, Any],
    deliver_smtp: bool = True,
) -> list[dict[str, Any]]:
    """
    Render notification from template, transmit via Python's smtplib, and record every sent
    message in the SQLite notifications table.
    """
    subject, body = render_notification(template_key, context)
    smtp_cfg = config.get("smtp", {})
    host = os.environ.get("SMTP_HOST", smtp_cfg.get("host", "127.0.0.1"))
    port = int(os.environ.get("SMTP_PORT", smtp_cfg.get("port", 10255)))
    sender = os.environ.get("SMTP_SENDER", smtp_cfg.get("sender", "servicedesk@apec.edu.kz"))
    smtp_user = os.environ.get("SMTP_USER", "")
    smtp_pass = os.environ.get("SMTP_PASS", "")
    use_tls = os.environ.get("SMTP_TLS", "0") == "1"

    if deliver_smtp and host in ("127.0.0.1", "localhost") and smtp_cfg.get("use_builtin_sink_if_offline", True):
        if "SMTP_PORT" not in os.environ:
            host, port = ensure_local_smtp_sink(port)

    sent_records: list[dict[str, Any]] = []
    for recipient in recipients:
        if not recipient:
            continue
        channel = "in-app-log"
        if deliver_smtp:
            msg = EmailMessage()
            msg["From"] = sender
            msg["To"] = recipient
            msg["Subject"] = subject
            msg.set_content(body)
            try:
                with smtplib.SMTP(host, port, timeout=3.0) as client:
                    if use_tls:
                        client.starttls()
                    if smtp_user and smtp_pass:
                        client.login(smtp_user, smtp_pass)
                    client.send_message(msg)
                channel = f"email (smtplib {host}:{port})"
            except Exception:
                channel = "in-app-log (smtp fallback)"

        conn.execute(
            """
            INSERT INTO notifications (ticket_id, time, recipient, channel, subject, body)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ticket_id, event_time, recipient, channel, subject, body),
        )
        sent_records.append(
            {
                "ticket_id": ticket_id,
                "time": event_time,
                "recipient": recipient,
                "channel": channel,
                "subject": subject,
                "body": body,
            }
        )

    conn.commit()
    return sent_records
