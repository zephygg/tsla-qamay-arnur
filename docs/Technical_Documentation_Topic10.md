# Technical Documentation: Maintenance Request Service Prototype (Topic №10)

**Institution:** APEC PetroTechnic Higher College (Atyrau, Kazakhstan)  
**Student:** Qamay Arnur, Group `SE 1-24`  
**Instructor:** Azamat Kayirov  
**Submission Date:** December 2026  

---

## 1. Introduction: Problem at the College and Project Goal

At **APEC PetroTechnic Higher College**, teaching and practical laboratory classes run continuously across **Learning Pavilion 9** and **Learning Pavilion 10** from **09:00 to 19:20** (with a midday break from **12:50 to 13:30**). Across 84 numbered rooms on three floors in the two pavilions, instructors and students rely daily on **Lenovo ThinkStation** workstations with Lenovo monitors, ceiling projectors, interactive boards, multifunction printers, wired and wireless network infrastructure, and classroom air conditioning. When equipment malfunctions today, problems are often reported informally through chat messages, phone calls, or hallway conversations. Without structured intake, minor requests (such as an office printer toner streak where a spare printer exists) compete directly with urgent classroom blockers (such as a ceiling projector shutting down during an active lecture or a network switch outage in a server room), callers receive no clear estimate of when repairs will finish, and management lacks objective records to measure workload or response quality.

The **goal of this project** is to design, implement, and validate an offline-capable, trilingual (**English** default, **Russian**, and **Kazakh**) web service prototype for campus maintenance requests (**ТО**) that automates prioritization, tracks promised repair deadlines across real college working hours, and sends plain-language progress updates at every stage.

To ensure clarity for both technical and non-technical stakeholders, key terms used in this document are defined once in plain words:
- **Incident:** an unplanned equipment breakdown or drop in quality that interrupts normal teaching or administrative work [1].
- **Service Request:** a routine, user-initiated request for standard maintenance, setup, or minor adjustment [1].
- **Impact:** a measure of how many people, study groups, or campus zones are affected by an issue [1].
- **Urgency:** a measure of how quickly a repair is needed before lessons, examinations, or daily operations are delayed [1].
- **Priority:** the rank (`P1` highest to `P4` lowest) assigned to a ticket so specialists always tackle the most critical work first [4].
- **Service Level Agreement (SLA):** the promised working time within which the support team commits to respond to and fix a reported issue [1].

---

## 2. Theoretical Foundations

### 2.1 Incident Management and Service Request Management
Modern IT Service Management (ITSM) standards separate reactive failure recovery from routine maintenance fulfillment while allowing a unified Service Desk portal to capture both seamlessly. In **ITIL 4 Foundation** (Chapter 5, Section 5.2.5 *Incident management*), an incident is defined as *"an unplanned interruption to a service or reduction in the quality of a service"*, and the purpose of the practice is to minimize negative impact by restoring normal operation as quickly as possible [1]. Conversely, Section 5.2.16 (*Service request management*) addresses pre-defined, user-initiated operational requests—such as replacing remote control batteries, calibrating a smart board ahead of next week's seminar, or servicing an office consumable—handling them in a predictable, user-friendly workflow [1].

The international standard **ISO/IEC 20000-1:2018** reinforces this operational structure under **Clause 8.6 (*Resolution and fulfilment*)**, distinguishing **Clause 8.6.1 (*Incident management*)** from **Clause 8.6.2 (*Service request management*)** [2]. Both clauses require every submission to be recorded with a unique identifier, classified by category, prioritized according to agreed business criteria, tracked through status transitions, escalated if targets are threatened, and closed with verifiable audit records [2]. In a college environment, presenting one intuitive "Submit Maintenance Request" form while letting an automated rule engine classify and rank urgency satisfies both ISO/IEC 20000-1:2018 traceability and user simplicity.

### 2.2 The ITIL Impact × Urgency Priority Matrix and Criticality Modifier
Human requesters naturally tend to label their own problems as "urgent" if asked to choose a priority directly. To prevent priority inflation, **ITIL 4** [1] and enterprise platforms such as **ServiceNow** (*Priority Data Lookup Rules*, `dl_u_priority` [4]) derive priority objectively from two orthogonal observables: **Impact** (scope of disruption) and **Urgency** (time sensitivity).

| Impact \ Urgency | High (Blocks lesson/exam now) | Medium (Needed within 24 h) | Low (Can wait / planned) |
| :--- | :---: | :---: | :---: |
| **High** (Whole pavilion / many groups) | **P1** | **P2** | **P3** |
| **Medium** (A class or study group) | **P2** | **P3** | **P4** |
| **Low** (1 person / single workstation) | **P3** | **P4** | **P4** |

Notice the intentional asymmetry in the lower-right quadrant (`Low × Medium → P4` and `Medium × Low → P4`), matching standard ServiceNow and ITIL lookup tables [4]: when an issue affects only one workstation with 24-hour tolerance or affects a single room without time pressure, assigning `P4` protects specialist capacity for active classroom blockers (`P1` and `P2`).

In academic facilities, however, certain rooms carry disproportionate institutional risk even when a problem initially appears localized. **ISO/IEC 20000-1:2018 Clause 8.6.1** mandates aligning prioritization with business criticality and major-incident exposure [2]. Therefore, our engine applies a deterministic **Critical-Location Bump Rule**: if a request originates in a room flagged `critical = true` (such as `Server Room 105`, `Assembly and Exam Hall 111`, or `Exam Computer Lab 201`), the computed priority increases by one level (`P4 → P3`, `P3 → P2`, `P2 → P1`), bounded at `P1`. Every ticket persists a human-readable `priority_reason` string explaining both the base matrix lookup and any critical-location adjustment.

### 2.3 Service Level Agreements (SLAs) and Lifecycle States
Under **ITIL 4 Section 5.2.15 (*Service level management*)** [1] and **ISO/IEC 20000-1:2018 Clause 8.3.3** [2], service targets must measure outcomes that matter to users rather than internal technical jargon. Two complementary time targets govern each priority level:
1. **First Response Time:** maximum working time from submission (`created_at`) until a specialist acknowledges and starts handling the ticket (`responded_at`).
2. **Resolution Time:** maximum net working time until normal equipment function is restored (`resolved_at`).

Following **Atlassian Jira Service Management** SLA best practices [3], an SLA clock must reflect responsibility boundaries across the five ticket lifecycle states (`New → In progress → Waiting for client → Resolved → Closed`):
- **Active Counting (`New`, `In progress`):** the support team owns the next action; business time accrues toward the deadline.
- **Proactive Warning (75% Threshold):** when elapsed business time reaches 75% of the target (`yellow` zone), an automated alert warns the assigned specialist *before* a breach occurs.
- **Paused (`Waiting for client`):** when a specialist cannot proceed without client input—for example, a locked classroom door or clarification of an error prompt—the SLA clock pauses (`[3]`). Pausing prevents penalizing technicians for client response latency while transparently informing the client that their timer is on hold.
- **Stopped (`Resolved`, `Closed`):** once the repair is finished (`Resolved`), the SLA clock stops permanently. The client receives a link to verify and close the request (`Closed`) or reopen it (`In progress`) if the fault persists.

### 2.4 Formal Business-Hours Deadline and Pause/Resume Algorithm
Measuring SLAs in raw 24-hour wall-clock time produces false breaches overnight, during weekends, and across national holidays. Let $W \subseteq \{0,\dots,6\}$ denote configured working weekdays ($\text{Mon}=0 \dots \text{Fri}=4$), $H$ denote the set of ISO holiday dates (including Kazakhstan public holidays such as `2026-12-16` Independence Day), and $[t_s, t_{b1}) \cup [t_{b2}, t_e)$ denote active daily working intervals in IANA time zone `Asia/Atyrau` ($\text{UTC}+05{:}00$). For APEC's real schedule (`09:00–19:20` with lunch break `12:50–13:30`), each active working day $d \notin H$ with $\text{weekday}(d) \in W$ yields two disjoint intervals:

$$I(d) = \bigl[\,(d, 09{:}00),\; (d, 12{:}50)\,\bigr) \;\cup\; \bigl[\,(d, 13{:}30),\; (d, 19{:}20)\,\bigr)$$

providing $230 + 350 = 580\text{ active campus minutes}$ ($9\text{ h }40\text{ min}$) per day (if no break is configured, $I(d) = [(d, t_s), (d, t_e))$).

1. **Elapsed Business Time $\Delta_B(t_1, t_2)$:** For any two timestamps $t_1 < t_2$, elapsed business seconds equal the measure of the intersection of $[t_1, t_2]$ with active daily intervals:

$$\Delta_B(t_1, t_2) = \sum_{d = \text{date}(t_1)}^{\text{date}(t_2)} \;\sum_{[a, b) \in I(d)} \max\!\bigl(0,\; \min(t_2, b) - \max(t_1, a)\bigr)$$

2. **Deadline Projection $D(t_0, S)$:** Given creation time $t_0$ and target business seconds $S$, the algorithm iterates chronologically over intervals $[a, b) \in I(d)$, setting $a' = \max(t_0, a)$ and consuming $\min(S_{\text{rem}}, b - a')$ until $S_{\text{rem}} = 0$, returning the exact deadline timestamp $t_{\text{due}} = a' + S_{\text{rem}}$.
3. **Pause/Resume Invariant:** Suppose a ticket with base resolution target $S(P)$ accumulates total paused business seconds $P_{\text{biz}} = \sum_k \Delta_B(t_{\text{pause},k}, t_{\text{resume},k})$. Instead of applying incremental floating shifts that could drift across midday breaks or holidays, the effective resolution deadline is recomputed deterministically from $t_0$:

$$t_{\text{due,eff}} = D\!\bigl(t_0,\; S(P) + P_{\text{biz}}\bigr), \qquad S_{\text{elapsed,net}}(t) = \Delta_B(t_0, t) - P_{\text{biz}}$$

This invariant guarantees exact second-level conservation of remaining working time across arbitrarily many pauses, lunch breaks, evenings, weekends, and public holidays.

---

## 3. System Design and Justification

### 3.1 Modular Offline Architecture
To guarantee sub-second response times (`< 1 s`) and zero risk of failure during an offline defense, the system uses a clean three-layer Python 3.12 + Flask architecture [5] with zero external CDN requests:
- **Domain Engine (`sla_engine.py`):** pure Python business-logic module with zero Flask/HTML imports. Implements `calculate_priority`, `add_business_seconds`, `business_seconds_between`, `apply_pause_resume`, and `evaluate_ticket_sla` using `zoneinfo.ZoneInfo("Asia/Atyrau")` [6]. Separating domain math makes all rules 100% unit-testable via `pytest`.
- **Persistence & Notification Layer (`db.py`, `notifier.py`):** single-file **SQLite 3** (`maintenance.db`) accessed exclusively with parameterized SQL (`?` placeholders) and HTML input sanitization (`html.escape`) [6]. Email delivery uses Python's `smtplib.SMTP` [6] backed by a built-in multi-threaded local RFC 5321 TCP SMTP sink (`127.0.0.1:10255`) when offline—or external Mailpit/SMTP via `SMTP_HOST`/`SMTP_PORT`—while archiving every message in the `notifications` table.
- **Presentation & Trilingual Layer (`app.py`, `i18n.py`, `templates/`, `static/`):** server-rendered Jinja2 HTML5 + responsive CSS3 (with light/dark theme toggle) + vanilla JavaScript (`app.js`). Supports instant switching across **English (`EN` default)**, **Russian (`RU`)**, and **Kazakh (`KZ`)**, plus a synchronized **Virtual Demo Clock (`×1`, `×60`, `×600`)** so a 4-hour `P1` timer visibly transitions from green (`<75%`) to yellow (`75–100%`) to red (`Breached`) in 24 seconds during a live presentation.

### 3.2 Relational Data Model
All five specification entities are implemented in `db.py` with foreign-key enforcement (`PRAGMA foreign_keys = ON`) and `15 s` busy-timeout concurrency protection:

| Table | Columns | Purpose & Design Justification |
| :--- | :--- | :--- |
| **`locations`** | `id`, `name`, `type`, `critical`, `pavilion`, `floor`, `room_code` | Populated from separate `Pavilion 9` and `Pavilion 10` arrays in `config.json`; `critical` triggers the +1 priority rule. |
| **`users`** | `id`, `name`, `role`, `email` | Stores `client`, `technician`, and `manager` accounts for assignment, escalation routing, and demo role switching. |
| **`tickets`** | `id`, `number`, `client_name`, `client_email`, `location_id`, `category`, `description`, `impact`, `urgency`, `priority`, `priority_reason`, `status`, `assigned_to`, `created_at`, `response_due`, `resolution_due`, `responded_at`, `resolved_at`, `paused_total`, `paused_at`, `sla_75_notified`, `sla_breach_notified` | Core lifecycle record (`TO-2026-XXXX`). Stores auditable `priority_reason`, ISO-8601 `Asia/Atyrau` timestamps, accumulated business pause seconds, and one-shot alert flags. |
| **`events`** | `id`, `ticket_id`, `time`, `type`, `text` | Immutable chronological audit log rendered on the Client Status timeline. |
| **`notifications`** | `id`, `ticket_id`, `time`, `recipient`, `channel`, `subject`, `body` | Complete proof log of every `smtplib` email sent to clients, technicians, and managers. |

### 3.3 Request Form Validation, Configurable SLA Table, and Plain-Language Templates
Every request form submission (`FR1`) is validated identically in vanilla JavaScript (`app.js`) and server-side (`db.validate_ticket_input`): `client_name` (required, 2–60 chars), `client_email` (RFC-compliant regex, ≤120 chars), `location_id` (existing room ID filterable by Pavilion 9 or Pavilion 10), `category` (`projector`, `pc`, `network`, `printer`, `board`, `other`), `description` (10–500 chars with live counter), `impact` (`low`/`medium`/`high`), and `urgency` (`high`/`medium`/`low`).

All priority rules and SLA targets reside in `config.json` so administrators can adjust schedules, holidays, or deadlines without modifying Python code. Because `FR3` defines `8 working hours = 1 working day`, multi-day SLA targets are expressed deterministically in working minutes (`1 working day = 480 working minutes`):

| Priority | Meaning | First Response | Resolution Target | Configured Minutes | Client Wording (No Jargon) |
| :---: | :--- | :--- | :--- | :---: | :--- |
| **P1** | Critical | 15 min | 4 working hours | `15` / `240` min | *"urgent priority"* |
| **P2** | High | 30 min | 8 working hours (1 working day) | `30` / `480` min | *"high priority"* |
| **P3** | Medium | 2 working hours | 3 working days (24 working hours) | `120` / `1440` min | *"standard priority"* |
| **P4** | Low | 1 working day | 5 working days (40 working hours) | `480` / `2400` min | *"planned priority"* |

All six notification templates (`ticket_created`, `technician_assigned`, `waiting_for_client`, `resolved`, `sla_warning_75`, `sla_breached`) live in `notification_templates.json`. Client emails contain **3–4 sentences** (strictly $\le 5$), **zero ITSM jargon** (no `"SLA"`, `"P1"`, `"incident"`, or `"ITIL"`), and **zero abbreviations** (writing `"hours"` and `"minutes"` in full, plus direct links to view status or confirm/reopen resolved tickets).

---

## 4. College (APEC PetroTechnic) Data and Assumptions

To ground the prototype in real operations at **APEC PetroTechnic Higher College**, actual campus structure, room numbering, workstation hardware, and class hours provided by the college context were combined with clearly labeled engineering assumptions where exact internal counts were unavailable:

| Parameter | Value Used in System | Classification & Justification |
| :--- | :--- | :--- |
| **Learning Buildings & Rooms** | **Pavilion 9** & **Pavilion 10**: Floor 1 (`101–111`), Floor 2 (`201–216`), Floor 3 (`301–315`) = **42 rooms/pavilion (84 rooms total)** | **Real APEC Data.** Stored as two separate editable room lists (`"Pavilion 9"` and `"Pavilion 10"`) in `config.json` so each pavilion can evolve independently. |
| **Campus Class Schedule** | Mon–Fri, **09:00–19:20**, lunch break **12:50–13:30**, `Asia/Atyrau` (UTC+5) | **Real APEC Data.** Gives `9 h 40 min` (`580 min`) of active instructional operation per weekday. |
| **Primary Workstation Hardware** | **Lenovo ThinkStation** towers with Lenovo ThinkVision monitors [7] | **Real APEC Data.** Represented under the generic `Computer / Workstation` category in the form dropdown. |
| **Critical Rooms (+1 Bump)** | Per pavilion: `105` (Server/Network Room), `111` (Assembly/Exam Hall), `201` (Exam Computer Lab) = **6 critical rooms** | **Justified Assumption.** Core network closets and active examination halls impact entire cohorts or high-stakes assessments. |
| **Maintained Equipment Inventory ($N$)** | **380 total units** across Pavilions 9 & 10: `216` Lenovo ThinkStation PCs (`6` labs × `24` PCs = `144` lab PCs + `46` classroom instructor PCs + `26` office/library PCs), `50` projectors, `14` interactive boards, `12` printers, `28` switches/Wi-Fi APs, `60` AC units | **Justified Assumption.** Scaled directly to 84 numbered rooms across two 3-floor teaching pavilions (~2.5 PCs and ~0.6 projectors per room on average). |
| **Support Staffing** | **2 IT Technicians** + **1 IT Manager** (using clean configurable placeholders in `config.json`) | **Justified Assumption.** Two staggered 8-hour shifts (`09:00–17:40` and `10:40–19:20`) are required to cover the `10 h 20 min` instructional day across two separate pavilions. |

**APEC Priority Examples with Justification:**
1. *Core switch uplink down in Pavilion 9 Room 105 (`TO-2026-0001`):* Affects all floors (`High` impact) during morning classes (`High` urgency) $\rightarrow$ **`P1`** (capped at `P1` in a critical server room; 15 min response, 4 h resolution).
2. *Ceiling projector thermal shutdown in Pavilion 9 Room 208 (`TO-2026-0002`):* Affects one seated lecture group (`Medium` impact) and blocks the lesson immediately (`High` urgency) $\rightarrow$ **`P2`** (30 min response, 8 h resolution). Similarly, three Lenovo ThinkStation PCs failing to boot in **Exam Lab 201** (`TO-2026-0003`) ahead of tomorrow's assessment start at `Medium × Medium = P3`, then bump automatically to **`P2`** because Room 201 is a critical exam lab.
3. *Office printer toner streaks in Pavilion 9 Room 104 (`TO-2026-0008`):* Single administrative office with a working spare printer nearby (`Low` impact, `Low` urgency) $\rightarrow$ **`P4`** (1 working day response, 5 working days resolution).

---

## 5. Engineering Calculations and Seed Data Consistency

All calculations below use APEC PetroTechnic's `380`-unit inventory across Pavilions 9 and 10 and match the 10-ticket demonstration database (`seed.py` / `/stats`).

### 5.1 Annual Ticket Volume Forecast
Let $N = 380$ be total maintained equipment units and $\lambda = 0.65\text{ requests/(unit}\cdot\text{year)}$ be the annual maintenance rate (accounting for projector dust-filter thermal trips in Atyrau's dry climate, DisplayPort/USB wear on shared student ThinkStations [7], toner/drum replacements, and seasonal AC servicing). Across $D = 250$ academic working days per year:

$$V_{\text{year}} = N \times \lambda = 380 \times 0.65 = 247\text{ tickets/year}, \qquad V_{\text{day}} = \frac{V_{\text{year}}}{D} = \frac{247}{250} = 0.988 \approx 0.99\text{ tickets/working day}$$

### 5.2 Priority Mix (Forecast Assumption vs. 10-Ticket Seed Data)
Based on ITSM academic benchmarks where routine `P3`/`P4` requests dominate while `P1` outages remain rare, we assume an annual priority mix of **P1 = 8%**, **P2 = 22%**, **P3 = 42%**, and **P4 = 28%**. Comparing this continuous forecast against our integer 10-ticket seed dataset (`seed.py` and `/stats` dashboard):

| Priority | Annual Forecast Mix (%) | Forecast Tickets / Year | Seed Dataset Count ($n=10$) | Seed Dataset Share (%) | Discretization Delta |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **P1** | 8.0% | ~20 | **1** (`TO-2026-0001`) | **10.0%** | +2.0% |
| **P2** | 22.0% | ~54 | **2** (`TO-2026-0002, 0003`) | **20.0%** | -2.0% |
| **P3** | 42.0% | ~104 | **4** (`TO-2026-0004..0007`) | **40.0%** | -2.0% |
| **P4** | 28.0% | ~69 | **3** (`TO-2026-0008..0010`) | **30.0%** | +2.0% |
| **Total** | **100.0%** | **247** | **10 tickets** | **100.0%** | $\max |\Delta| = 2.0\%$ |

The 10-ticket seed sample matches the theoretical distribution within the minimum possible $\pm 2\%$ integer rounding step for $n = 10$ while covering all 6 equipment categories (`3` PC, `2` Projector, `2` Network, `1` Printer, `1` Interactive Board, `1` AC/Other).

### 5.3 Workload and Technician Capacity Check
Using realistic hands-on repair durations ($h_{\text{P1}} = 2.5\text{ h}$ for network/server recovery, $h_{\text{P2}} = 1.5\text{ h}$ for ThinkStation image/projector service [7], $h_{\text{P3}} = 1.0\text{ h}$ for board calibration/cabling, $h_{\text{P4}} = 0.5\text{ h}$ for consumables), the weighted mean active handling time $\bar{H}$ is:

$$\bar{H} = 0.08(2.5) + 0.22(1.5) + 0.42(1.0) + 0.28(0.5) = 0.20 + 0.33 + 0.42 + 0.14 = 1.09\text{ hours/ticket}$$

*(In the 10-ticket seed database, average elapsed business time from creation to resolution across the 6 completed tickets—which includes technician transit and queue wait—is **2.07 hours**, and average first response time is **34.1 minutes**, comfortably inside all SLA targets.)*

Daily active repair workload is $W_{\text{day}} = 0.988 \times 1.09 = 1.077 \approx \mathbf{1.08\text{ hours/day}}$. Each technician works an 8-hour shift with approximately $C_1 = 6.0\text{ productive repair hours/day}$ (after preventive morning checks, inventory logging, and walking between Pavilion 9 and Pavilion 10):
- **Single-technician check:** utilization would be $1.08 / 6.0 = 18.0\%$ normally and $4.31 / 6.0 = 71.8\%$ during a $4\times$ semester-start or exam-week surge—and one 8-hour shift **cannot cover APEC's 10 h 20 min (`09:00–19:20`) class schedule**.
- **Two-technician staggered capacity ($C_2 = 12.0\text{ h/day}$):**

$$U_{\text{normal}} = \frac{1.08}{12.0} = \mathbf{9.0\%}, \qquad U_{\text{peak (4}\times\text{)}} = \frac{4 \times 1.077}{12.0} = \frac{4.31}{12.0} = \mathbf{35.9\% \approx 36\%}$$

**Conclusion:** **2 technicians** on staggered shifts (`09:00–17:40` and `10:40–19:20`) keep even $4\times$ peak utilization at $36\%$ (well below queuing saturation), ensure continuous `09:00–19:20` coverage across both Pavilion 9 and Pavilion 10, and guarantee immediate `15 min` `P1` availability when the other technician is engaged in a classroom repair.

### 5.4 SLA Compliance Verification (Target $\ge 90\%$)
Evaluating all $n = 10$ seed tickets at the demo reference clock (`Friday, 18 December 2026, 10:30 Asia/Atyrau`):
- **Completed tickets (`Resolved` / `Closed`):** 6 of 6 resolved before `resolution_due` $\rightarrow \mathbf{100.0\%}$ resolved within SLA.
- **Active tickets (`New`, `In progress`, `Waiting for client`):** 3 within SLA (`TO-2026-0003` active `P2`, `TO-2026-0004` paused `P3`, `TO-2026-0010` new `P4`) and **1 breached** (`TO-2026-0007`, created Monday 14 Dec 10:00, skipped Wednesday 16 Dec Independence Day holiday, missed Thursday 17 Dec 15:20 deadline).
- **Overall Within-SLA Compliance:**

$$\text{SLA Compliance} = \frac{N_{\text{within SLA}}}{N_{\text{total}}} = \frac{9}{10} = \mathbf{90.0\%} \ge 90.0\%\text{ target}$$

### 5.5 Downtime Cost Justification
In an APEC computer lab (24 student Lenovo ThinkStation seats), a 2-hour double-period outage costs $24 \text{ students} \times 2.0\text{ h} = \mathbf{48.0\text{ student-hours}}$ of lost practical instruction. During a whole-pavilion network failure affecting 12 active classes ($\approx 264$ students), treating the ticket as an unprioritized 3-day (`24 working hours`) request would forfeit $264 \times 24 = \mathbf{6,336\text{ student-hours}}$. Enforcing the **`P1` SLA (`15 min` response, `4 working hours` ceiling; `1.67 h` actual fix on `TO-2026-0001`)** caps worst-case exposure by over **83%** and prevents cancelling accredited practical exams.

---

## 6. Demo Walkthrough, Test Verification Table, and Screenshots

### 6.1 Automated & Live Test Verification Table (`pytest -v`: 24/24 Passed)
Running `pytest -v` executes 24 automated unit, validation, security, and end-to-end tests in `6.34 s` with **100% pass rate**:

| Test Case / Requirement | Input | Expected Output | Actual Output | Result |
| :--- | :--- | :--- | :--- | :---: |
| **TC-01: ITIL 3×3 Matrix (9 combos)** | All 9 `(impact, urgency)` pairs (`high/med/low`), non-critical room | Exact `P1` (1), `P2` (2), `P3` (3), `P4` (3) + plain reason | All 9 pairs matched exact ITIL matrix & reason string | **PASS** |
| **TC-02: Critical-Room Bump & Cap** | `Med×High` in Room 111 Exam Hall (`critical=1`); `High×High` in Room 105 Server Room | `P2 → P1` bumped; `P1 → P1` capped (never above `P1`) | `TO-2026-0011` bumped to `P1`; `TO-2026-0001` stayed `P1` | **PASS** |
| **TC-03: Lunch Break & Same-Day SLA** | `2026-12-17 12:30` + `30 min` (`P2` response) across `12:50–13:30` break | Skips 40m break: `20m` before + `10m` after $\rightarrow$ `13:40` | `2026-12-17T13:40:00+05:00` | **PASS** |
| **TC-04: Evening, Weekend & Holiday** | `2026-12-15 18:20` + `4 h` (`P1`) across `2026-12-16` Independence Day | `1 h` Tue + `0 h` Wed holiday + `3 h` Thu $\rightarrow$ `Thu 12:00` | `2026-12-17T12:00:00+05:00` (weekend Fri$\to$Mon `12:00`) | **PASS** |
| **TC-05: Pause & Resume Invariant** | `P1` created `09:00` (due `13:40`), paused `10:00–11:30` (`1.5 h` biz) | Elapsed frozen at `1.0 h` while paused; due shifts to `15:10` | `paused_total = 5400s`; `resolution_due = 15:10` | **PASS** |
| **TC-06: Live `×600` Breach Escalation** | Advance clock past 75% and 100% on `TO-2026-0011` (`P1`, 4 h SLA) | Yellow at 75% (`sla_warning_75`); Red >100% (`sla_breached` to tech + mgr) | Card turned Red (`198%`); both `smtplib` alerts logged | **PASS** |
| **TC-07: Plain-Language Emails & SMTP** | Render all 6 templates & deliver via `smtplib` to local TCP sink | Zero `"SLA"`/`"P1"`/`"incident"`/abbreviations; $\le 5$ sentences | 0 banned terms, 3–4 sentences each, `smtplib` TCP `250 OK` | **PASS** |
| **TC-08: Validation & XSS Escaping** | Empty fields, bad email, `<10` / `>500` desc, `<script>alert(1)</script>` | HTTP `400` on invalid inputs; `<script>` safely HTML-escaped | HTTP `400` with field messages; `&lt;script&gt;` escaped | **PASS** |

### 6.2 Live End-to-End Flow Screenshots

**Flow 1 — Client Request Submission & Critical-Room Priority Bump (`http://127.0.0.1:5000`):** Submitting a projector failure in `Pavilion 9, Room 111 (Assembly and Exam Hall)` with Medium impact and High urgency automatically bumps `P2 → P1`, calculates the business-hours deadline (`Friday, 18 December at 15:11`), and dispatches the plain-language confirmation email.

![Flow 1: Request Created with Automatic Priority Bump](screenshots/flow1_request_created.png)

**Flow 2 — Technician Service Desk Queue, Live SLA Timers & Demo Speed Breach (`http://127.0.0.1:5000/admin`):** Tickets sort automatically by priority (`P1 → P4`) and remaining working time. Using the Demo Speed controls (`×600` / `+30m`), `TO-2026-0011` transitions through the 75% warning threshold into red `BREACHED` status, escalating via `smtplib` to both the technician and IT manager.

![Flow 2: Technician Queue and Demo Speed SLA Breach](screenshots/flow2_admin_sla_breach.png)

**Flow 3 — Statistics Dashboard & Seed Calculation Alignment (`http://127.0.0.1:5000/stats`):** Displays `10` total requests across Pavilions 9 & 10, `90.0%` overall within-SLA compliance (`9 of 10`), `100.0%` resolved within SLA (`6 of 6`), `34.1 min` average first response, `2.07 h` average resolution time, and priority/category distributions matching Chapter 5.

![Flow 3: Statistics Dashboard Matching Engineering Calculations](screenshots/flow3_statistics_dashboard.png)

---

## 7. Summary for a Manager

This web service gives APEC PetroTechnic students, instructors, and staff one simple online place in English, Russian, and Kazakh to report broken classroom or laboratory equipment across Pavilion 9 and Pavilion 10 and track repair progress without phone calls. Every new request is ranked automatically by how many people are affected, how soon the room is needed for classes or examinations, and whether the room is a critical exam hall or server room. Urgent whole-building or exam problems are promised a fix within four working hours, active single-class problems within one working day, standard requests within three working days, and minor routine items within five working days, counting only real college working hours from 09:00 to 19:20. By directing specialists to high-impact classroom breakdowns first and warning them automatically before deadlines slip, the service prevents hundreds of lost student learning hours and gives management clear monthly performance numbers. Running the system requires no paid cloud servers or outside internet connection—only two staggered-shift college technicians covering the full teaching day, an up-to-date room list for Pavilions 9 and 10, and one local campus computer to host the portal. As a practical next step, the college can run a two-week pilot in Pavilion 9 and Pavilion 10 during classes, connect the college mail account, and review the built-in statistics dashboard to finalize permanent repair targets.

---

## 8. Sources

1. **AXELOS**, *ITIL Foundation: ITIL 4 Edition*. London: TSO (The Stationery Office), 2019 — Chapter 5 (*ITIL management practices*): Section 5.2.5 (*Incident management*), Section 5.2.15 (*Service level management*), and Section 5.2.16 (*Service request management*).
2. **ISO/IEC**, *ISO/IEC 20000-1:2018 — Information technology — Service management — Part 1: Service management system requirements*, 3rd ed. Geneva: International Organization for Standardization, 2018 — Clause 8.3.3 (*Service level management*), Clause 8.6.1 (*Incident management*), and Clause 8.6.2 (*Service request management*).
3. **Atlassian**, *Jira Service Management Cloud Documentation: Set up SLAs, working-hours calendars, and pause conditions*, Atlassian Support Documentation, accessed December 2026. Available: https://support.atlassian.com/jira-service-management-cloud/docs/create-service-level-agreements-slas/
4. **ServiceNow**, *IT Service Management (ITSM) Product Documentation: Priority Data Lookup Rules (Impact and Urgency Matrix)*, ServiceNow Documentation, accessed December 2026. Available: https://www.servicenow.com/docs/
5. **Pallets Projects**, *Flask Web Development Framework Documentation (Version 3.1.x)* — Application Factories, Jinja2 Autoescaping, and Session Handling, accessed December 2026. Available: https://flask.palletsprojects.com/
6. **Python Software Foundation & SQLite Consortium**, *Python 3.12 Standard Library Reference (`sqlite3`, `smtplib`, `zoneinfo`)*, https://docs.python.org/3.12/library/, and *SQLite 3 Official Documentation*, https://www.sqlite.org/docs.html, accessed December 2026.
7. **Lenovo**, *ThinkStation P3 Tower / P360 Hardware Maintenance Manual* — Customer Replaceable Units (CRU), DisplayPort and Front-Panel I/O Diagnostics, and Preventive Thermal Servicing. Lenovo Support Documentation, accessed December 2026. Available: https://support.lenovo.com/
