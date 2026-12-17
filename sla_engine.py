"""
Pure business-logic module for ITIL priority assignment and business-hours SLA calculation.
Contains zero UI or web-framework dependencies so every rule is independently unit-testable.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

VALID_LEVELS = ("low", "medium", "high")
PRIORITY_ORDER = ["P1", "P2", "P3", "P4"]


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load service configuration JSON from disk."""
    path = Path(config_path) if config_path else Path(__file__).resolve().parent / "config.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_timezone(config: dict[str, Any]) -> ZoneInfo:
    """Return the configured IANA timezone (default Asia/Atyrau)."""
    return ZoneInfo(config.get("timezone", "Asia/Atyrau"))


def parse_iso_dt(value: str | datetime, config: dict[str, Any]) -> datetime:
    """Parse an ISO-8601 datetime string (or naive/aware datetime) into configured timezone."""
    tz = get_timezone(config)
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _parse_hhmm(hhmm: str) -> time:
    parts = hhmm.strip().split(":")
    return time(int(parts[0]), int(parts[1]), 0)


def calculate_priority(
    impact: str,
    urgency: str,
    is_critical_location: bool,
    config: dict[str, Any],
    location_name: str = "",
) -> tuple[str, str]:
    """
    Compute ITIL priority (P1..P4) from impact x urgency matrix plus critical-location bump.
    Returns (priority, plain_text_priority_reason).
    """
    imp = (impact or "").strip().lower()
    urg = (urgency or "").strip().lower()
    if imp not in VALID_LEVELS:
        raise ValueError(f"Invalid impact '{impact}'. Expected one of {VALID_LEVELS}.")
    if urg not in VALID_LEVELS:
        raise ValueError(f"Invalid urgency '{urgency}'. Expected one of {VALID_LEVELS}.")

    matrix = config["priority_matrix"]
    base_priority = matrix[imp][urg]
    reason = f"{imp.capitalize()} impact + {urg} urgency -> {base_priority}"

    final_priority = base_priority
    if is_critical_location and config.get("critical_location_bump", True):
        idx = PRIORITY_ORDER.index(base_priority)
        loc_suffix = f" ({location_name})" if location_name else ""
        if idx > 0:
            final_priority = PRIORITY_ORDER[idx - 1]
            reason = (
                f"{imp.capitalize()} impact + {urg} urgency -> {base_priority}; "
                f"critical location{loc_suffix} -> bumped to {final_priority}"
            )
        else:
            reason = (
                f"{imp.capitalize()} impact + {urg} urgency -> P1; "
                f"critical location{loc_suffix} -> remains P1"
            )

    return final_priority, reason


def get_business_intervals_for_date(
    target_date: date,
    config: dict[str, Any],
) -> list[tuple[datetime, datetime]]:
    """
    Return the active working-hour intervals for a given calendar date in configured timezone.
    Excludes weekends, configured holidays, and optional midday break window.
    """
    cal = config["business_calendar"]
    workdays = set(cal.get("workdays", [0, 1, 2, 3, 4]))
    holidays = set(cal.get("holidays", []))

    if target_date.weekday() not in workdays:
        return []
    if target_date.isoformat() in holidays:
        return []

    tz = get_timezone(config)
    start_t = _parse_hhmm(cal["start"])
    end_t = _parse_hhmm(cal["end"])
    day_start = datetime.combine(target_date, start_t, tzinfo=tz)
    day_end = datetime.combine(target_date, end_t, tzinfo=tz)

    if day_end <= day_start:
        return []

    break_start_str = cal.get("break_start")
    break_end_str = cal.get("break_end")
    if break_start_str and break_end_str:
        b_start = datetime.combine(target_date, _parse_hhmm(break_start_str), tzinfo=tz)
        b_end = datetime.combine(target_date, _parse_hhmm(break_end_str), tzinfo=tz)
        if day_start < b_start < b_end < day_end:
            return [(day_start, b_start), (b_end, day_end)]

    return [(day_start, day_end)]


def is_within_business_hours(dt: datetime | str, config: dict[str, Any]) -> bool:
    """Return True if dt falls inside an active business interval."""
    current = parse_iso_dt(dt, config)
    for iv_start, iv_end in get_business_intervals_for_date(current.date(), config):
        if iv_start <= current < iv_end:
            return True
    return False


def next_business_moment(dt: datetime | str, config: dict[str, Any]) -> datetime:
    """If dt is inside business hours return dt; otherwise return start of next business interval."""
    current = parse_iso_dt(dt, config)
    check_date = current.date()
    for _ in range(370):
        for iv_start, iv_end in get_business_intervals_for_date(check_date, config):
            if current < iv_start:
                return iv_start
            if iv_start <= current < iv_end:
                return current
        check_date += timedelta(days=1)
    raise RuntimeError("No active business days found within 370 days; check calendar config.")


def add_business_seconds(
    start_dt: datetime | str,
    duration_seconds: float,
    config: dict[str, Any],
) -> datetime:
    """
    Advance start_dt by duration_seconds counting only configured business time.
    """
    current = parse_iso_dt(start_dt, config)
    if duration_seconds <= 0:
        return next_business_moment(current, config)

    remaining = float(duration_seconds)
    check_date = current.date()

    for _ in range(730):
        intervals = get_business_intervals_for_date(check_date, config)
        for iv_start, iv_end in intervals:
            if iv_end <= current:
                continue
            eff_start = current if current > iv_start else iv_start
            available = (iv_end - eff_start).total_seconds()
            if remaining <= available + 1e-9:
                return eff_start + timedelta(seconds=remaining)
            remaining -= available
        check_date += timedelta(days=1)

    raise RuntimeError("SLA deadline exceeded 730-day calendar horizon.")


def add_business_minutes(
    start_dt: datetime | str,
    duration_minutes: float,
    config: dict[str, Any],
) -> datetime:
    """Advance start_dt by duration_minutes of business time."""
    return add_business_seconds(start_dt, duration_minutes * 60.0, config)


def business_seconds_between(
    start_dt: datetime | str,
    end_dt: datetime | str,
    config: dict[str, Any],
) -> float:
    """
    Compute exact business seconds elapsed between start_dt and end_dt.
    Returns 0.0 if end_dt <= start_dt.
    """
    s_dt = parse_iso_dt(start_dt, config)
    e_dt = parse_iso_dt(end_dt, config)
    if e_dt <= s_dt:
        return 0.0

    total = 0.0
    check_date = s_dt.date()
    end_date = e_dt.date()

    while check_date <= end_date:
        for iv_start, iv_end in get_business_intervals_for_date(check_date, config):
            seg_start = s_dt if s_dt > iv_start else iv_start
            seg_end = e_dt if e_dt < iv_end else iv_end
            if seg_end > seg_start:
                total += (seg_end - seg_start).total_seconds()
        check_date += timedelta(days=1)

    return total


def compute_initial_deadlines(
    created_at: datetime | str,
    priority: str,
    config: dict[str, Any],
) -> tuple[datetime, datetime]:
    """
    Compute (response_due, resolution_due) at ticket creation time.
    """
    targets = config["sla_targets"][priority]
    resp_due = add_business_minutes(created_at, targets["response_minutes"], config)
    res_due = add_business_minutes(created_at, targets["resolution_minutes"], config)
    return resp_due, res_due


def apply_pause_resume(
    created_at: datetime | str,
    priority: str,
    paused_total_seconds: float,
    paused_at: datetime | str | None,
    resumed_at: datetime | str,
    responded_at: datetime | str | None,
    config: dict[str, Any],
) -> dict[str, Any]:
    """
    Calculate updated paused_total and shifted deadlines when leaving 'Waiting for client'.
    """
    base_paused = float(paused_total_seconds or 0.0)
    added_pause = 0.0
    if paused_at:
        added_pause = business_seconds_between(paused_at, resumed_at, config)
    new_paused_total = base_paused + added_pause

    targets = config["sla_targets"][priority]
    total_res_sec = targets["resolution_minutes"] * 60.0
    total_resp_sec = targets["response_minutes"] * 60.0

    new_resolution_due = add_business_seconds(
        created_at, total_res_sec + new_paused_total, config
    )
    if responded_at:
        new_response_due = add_business_seconds(created_at, total_resp_sec, config)
    else:
        new_response_due = add_business_seconds(
            created_at, total_resp_sec + new_paused_total, config
        )

    return {
        "paused_total": round(new_paused_total, 2),
        "added_pause_seconds": round(added_pause, 2),
        "response_due": new_response_due,
        "resolution_due": new_resolution_due,
    }


def evaluate_ticket_sla(
    ticket: dict[str, Any],
    now_dt: datetime | str,
    config: dict[str, Any],
) -> dict[str, Any]:
    """
    Evaluate full live SLA metrics for a ticket dictionary at moment now_dt.
    Supports active timers, paused ('Waiting for client') timers, and stopped ('Resolved'/'Closed') timers.
    """
    now = parse_iso_dt(now_dt, config)
    created = parse_iso_dt(ticket["created_at"], config)
    priority = ticket["priority"]
    status = ticket["status"]
    targets = config["sla_targets"][priority]

    total_res_sec = float(targets["resolution_minutes"] * 60.0)
    paused_total = float(ticket.get("paused_total") or 0.0)
    paused_at_raw = ticket.get("paused_at")
    resolved_at_raw = ticket.get("resolved_at")

    is_paused = status == "Waiting for client"
    is_stopped = status in ("Resolved", "Closed")

    active_pause_sec = 0.0
    if is_paused and paused_at_raw:
        active_pause_sec = business_seconds_between(paused_at_raw, now, config)

    effective_paused_sec = paused_total + active_pause_sec

    if is_stopped and resolved_at_raw:
        end_ref = parse_iso_dt(resolved_at_raw, config)
    elif is_paused and paused_at_raw:
        end_ref = parse_iso_dt(paused_at_raw, config)
        effective_paused_sec = paused_total
    else:
        end_ref = now

    gross_elapsed = business_seconds_between(created, end_ref, config)
    net_elapsed = max(0.0, gross_elapsed - effective_paused_sec)
    remaining_sec = total_res_sec - net_elapsed
    percent_used = (net_elapsed / total_res_sec * 100.0) if total_res_sec > 0 else 0.0

    effective_due = add_business_seconds(
        created,
        total_res_sec + (paused_total + active_pause_sec),
        config,
    )

    is_breached = net_elapsed > (total_res_sec + 0.5)
    warning_threshold = float(config.get("sla_warning_threshold_percent", 75))
    is_warning = (not is_breached) and (percent_used >= warning_threshold)

    if is_breached:
        color = "red"
    elif is_warning:
        color = "yellow"
    else:
        color = "green"

    return {
        "total_seconds": round(total_res_sec, 1),
        "elapsed_seconds": round(net_elapsed, 1),
        "remaining_seconds": round(remaining_sec, 1),
        "overdue_seconds": round(max(0.0, -remaining_sec), 1),
        "paused_seconds": round(paused_total + active_pause_sec, 1),
        "percent_used": round(percent_used, 1),
        "percent_capped": round(min(100.0, max(0.0, percent_used)), 1),
        "is_paused": is_paused,
        "is_stopped": is_stopped,
        "is_warning": is_warning,
        "is_breached": is_breached,
        "color": color,
        "effective_resolution_due": effective_due.isoformat(),
        "effective_resolution_due_dt": effective_due,
    }


def format_duration_full_words(seconds: float, lang: str = "en") -> str:
    """
    Format a duration in full words with ZERO abbreviations (suitable for client/staff notifications).
    """
    total_minutes = max(1, int(round(abs(seconds) / 60.0)))
    hours = total_minutes // 60
    minutes = total_minutes % 60

    if lang == "ru":
        parts = []
        if hours:
            parts.append(f"{hours} ч.")
        if minutes or not parts:
            parts.append(f"{minutes} мин.")
        return " ".join(parts)
    if lang == "kz":
        parts = []
        if hours:
            parts.append(f"{hours} сағат")
        if minutes or not parts:
            parts.append(f"{minutes} минут")
        return " ".join(parts)

    parts = []
    if hours == 1:
        parts.append("1 hour")
    elif hours > 1:
        parts.append(f"{hours} hours")

    if minutes == 1:
        parts.append("1 minute")
    elif minutes > 1 or not parts:
        parts.append(f"{minutes} minutes")

    return " and ".join(parts)


def format_plain_datetime(dt_val: datetime | str, config: dict[str, Any], lang: str = "en") -> str:
    """
    Format a deadline in friendly plain words without abbreviations, e.g. 'Friday, 18 December at 14:10'.
    """
    dt = parse_iso_dt(dt_val, config)
    weekdays_en = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    months_en = [
        "", "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]
    weekdays_ru = [
        "в понедельник", "во вторник", "в среду", "в четверг",
        "в пятницу", "в субботу", "в воскресенье",
    ]
    months_ru = [
        "", "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    ]
    weekdays_kz = [
        "дүйсенбі", "сейсенбі", "сәрсенбі", "бейсенбі",
        "жұма", "сенбі", "жексенбі",
    ]
    months_kz = [
        "", "қаңтар", "ақпан", "наурыз", "сәуір", "мамыр", "маусым",
        "шілде", "тамыз", "қыркүйек", "қазан", "қараша", "желтоқсан",
    ]

    hhmm = dt.strftime("%H:%M")
    if lang == "ru":
        return f"{weekdays_ru[dt.weekday()]}, {dt.day} {months_ru[dt.month]} в {hhmm}"
    if lang == "kz":
        return f"{weekdays_kz[dt.weekday()]}, {dt.day} {months_kz[dt.month]} сағат {hhmm}"
    return f"{weekdays_en[dt.weekday()]}, {dt.day} {months_en[dt.month]} at {hhmm}"
