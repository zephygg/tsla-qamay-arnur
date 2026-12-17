# APEC PetroTechnic Maintenance Request Service Prototype (Topic №10)

A standalone, offline-ready ITIL 4 Maintenance Request & SLA Tracking Web Service adapted for **APEC PetroTechnic Higher College** (Pavilions 9 and 10, `Asia/Atyrau` business schedule `09:00–19:20` with lunch break `12:50–13:30`).

## Quick Setup in 3 Steps

1. **Install dependencies** (Python 3.11+):
   ```bash
   pip install -r requirements.txt
   ```
2. **(Optional) Load or reset the 10 demo requests**:
   ```bash
   python seed.py
   ```
   *(If `maintenance.db` does not exist yet, `python app.py` creates and seeds it automatically.)*
3. **Run the web service with one command**:
   ```bash
   python app.py
   ```
   Open **http://127.0.0.1:5000** in your browser.

---

## Key Features & Technical Highlights

- **Trilingual UI (`EN` default, `RU`, `KZ`)** + **Light / Dark Theme** toggle — works **100% offline** with zero external CDN dependencies.
- **ITIL 3×3 Impact × Urgency Priority Matrix (`P1`–`P4`)** + **Critical Room Bump** (`Server Room 105`, `Assembly/Exam Hall 111`, `Exam Computer Lab 201`) stored in [`config.json`](config.json).
- **Separate Editable Room Lists for Pavilion 9 & Pavilion 10** (`101–111`, `201–216`, `301–315` per pavilion) in [`config.json`](config.json).
- **Business-Hours SLA Engine** ([`sla_engine.py`](sla_engine.py)): counts only configured business hours (`Mon–Fri 09:00–19:20` excluding `12:50–13:30` break and Kazakhstan public holidays in `Asia/Atyrau`), pauses in `Waiting for client`, stops in `Resolved`, and provides live **Demo Speed Multipliers (`×1`, `×60`, `×600`)**.
- **Plain-Language Notifications via `smtplib`** ([`notifier.py`](notifier.py) & [`notification_templates.json`](notification_templates.json)): zero jargon, zero abbreviations, ≤ 5 sentences, delivered over TCP SMTP to a built-in local SMTP sink (or external Mailpit / real SMTP via `SMTP_HOST` and `SMTP_PORT`) and archived in the in-app **Notification Log**.

## Useful Commands

- **Run unit & validation tests (`pytest`)**:
  ```bash
  pytest -v
  ```
- **Reset database cleanly** (or `python reset_db.py --seed` to reload demo data):
  ```bash
  python reset_db.py
  ```
