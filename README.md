<div align="center">

# Institute Management System

**An enrollment-first Django ERP for computer-training institutes with flexible student schedules.**

Manage admissions, individualized timetables, live attendance, syllabus progress,
fee collection, reporting, and audit history from one branch-aware system.

Built by **Krishnakumar G**.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.2%20LTS-092E20?style=for-the-badge&logo=django&logoColor=white)
![Test suite](https://img.shields.io/badge/test%20suite-287%20tests-2ea44f?style=for-the-badge)
![License](https://img.shields.io/badge/license-MIT-f5c518?style=for-the-badge)

</div>

---

## Why this project exists

Many computer-education centres do not operate as fixed batches. A learner may
join on any date, attend on a personal weekly schedule, reschedule one session,
take an extra class, or work through a course at an individual pace. A rigid
batch-based model cannot represent that cleanly.

This system makes the **enrollment** the centre of operations. Each enrollment
owns its schedule, attendance history, topic progress, fee terms, payments, and
completion state while the student remains a single master record.

```mermaid
flowchart LR
    Student[Student profile] --> Enrollment[Course enrollment]
    Enrollment --> Schedule[Recurring schedule<br/>templates and exceptions]
    Enrollment --> Attendance[Attendance<br/>segments and topics]
    Enrollment --> Progress[Syllabus progress<br/>and attended hours]
    Enrollment --> Fees[Fee account<br/>installments and receipts]
    Enrollment --> Completion[Completion and<br/>certificate tracking]
```

## Highlights

| Area | What the system delivers |
|---|---|
| **Operations dashboard** | Branch and period filters, active students, expected arrivals, live check-ins, daily collections, outstanding fees, and upcoming completions. |
| **Student lifecycle** | Paginated master records plus separately paginated ongoing, completed, and closed course enrollments. |
| **Flexible scheduling** | Recurring weekly sessions, effective date ranges, reusable templates, cancellations, reschedules, extra sessions, and walk-ins. |
| **Attendance** | Expected-today workspace, multiple check-in segments, present/late/leave states, covered topics, and audited corrections. |
| **Learning progress** | Topic-level states, independent academic-completion and attended-hours metrics, trainer attribution, and a completion review. |
| **Fees** | Historical fee snapshots, installment plans, due states, FIFO allocation, printable receipt-numbered payments, balances, and audited voiding. |
| **Reports and audit** | Independently paginated report tables with full filtered CSV exports, plus append-only application audit events with before/after data. |
| **Access control** | Five role baselines, granular Django permissions, and a branch-restriction marker for safe custom roles. |
| **Desktop operations** | Tkinter control panel for local readiness, owned server start/stop, rotating logs, data backups, restore drills, and guarded offline recovery. |

## Feature tour

### Flexible schedules without mandatory batches

- Give every enrollment its own recurring weekly timetable.
- Copy reusable schedule templates into an enrollment.
- Cancel or reschedule one occurrence without rewriting the permanent schedule.
- Add one-off extra sessions and support unscheduled walk-ins.
- Forecast scheduled sessions for any date from recurring schedules and exceptions.

### Attendance that reflects real training sessions

- Check students in and out from a daily operations screen.
- Record multiple non-overlapping attendance segments on the same day.
- Capture the trainer and course topics covered during a session.
- Keep the original schedule snapshot even when a timetable later changes.
- Correct status or time data through reasoned, audited workflows instead of deleting history.

### Progress and finance remain historically accurate

- Track each active course topic as not started, in progress, completed, or needing a revisit.
- Calculate syllabus completion separately from time actually attended.
- Snapshot agreed fee and discount terms at enrollment time.
- Freeze sensitive fee-plan changes after a receipt has been issued.
- Void payments with a reason while preserving the ledger and audit trail.

### Reporting built into daily operations

- Search and filter students, staff, courses, enrollments, fees, attendance, and progress.
- Export operational reports to CSV with spreadsheet formula-injection protection.
- Inspect security-sensitive changes through a read-only audit log.
- Keep branch operators inside the branch linked to their staff profile.

## Technology

| Layer | Choice |
|---|---|
| Backend | Python and Django 5.2 LTS |
| UI | Server-rendered Django templates, custom responsive CSS, and minimal vanilla JavaScript |
| Database | SQLite for the Version 1 single-server/LAN deployment |
| Media | Pillow validation and authenticated, permission-checked photo delivery |
| Static files | WhiteNoise with compressed manifest storage |
| Windows serving | Waitress through the checked-in PowerShell launcher |
| Desktop operations | Standard-library Tkinter control panel with shared server/recovery locking |
| Testing | Django's built-in test framework |

The application has no Node build step, SPA framework, or public CDN dependency.

## Quick start

### Requirements

- Python 3.10–3.14; Python 3.12 is recommended
- Windows, Linux, or macOS
- A modern web browser

From the project directory in Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py bootstrap_institute --branch-code MAIN --branch-name "Main Centre"
python manage.py createsuperuser
python manage.py runserver
```

Open <http://127.0.0.1:8000/accounts/login/> and sign in with the superuser you
created. The repository contains **no default username or password**.

On Windows, the optional local operations GUI can then be opened by
double-clicking `deploy\windows\start-control-panel.cmd`, or with:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\deploy\windows\start-control-panel.ps1
```

See the [Server Control Panel guide](docs/SERVER_CONTROL_PANEL.md) before using
its production or live-recovery actions.

The bootstrap command is safe to rerun. It creates missing student categories,
restores the built-in role baselines, and optionally creates the requested
branch. It does not create demo students or financial data.

For environment variables and production-safe settings, read
[Configuration](docs/CONFIGURATION.md).

## Built-in roles

| Role | Baseline responsibility |
|---|---|
| **Super Administrator** | Full operational, account, report, and audit visibility. |
| **Branch Administrator** | Manage the linked branch's students, staff, courses, schedules, attendance, progress, fees, and reports. |
| **Receptionist** | Handle student records, enrollments, schedules, and daily attendance without baseline finance access. |
| **Trainer** | Take attendance, record covered topics, and update syllabus progress without baseline fee access. |
| **Accountant** | Manage installments, collect or void payments, and run financial reports without progress editing. |

The bootstrap command resets these built-in baselines on every run. Use a
separate custom functional group plus the zero-permission **Branch Restricted**
marker for a bespoke branch role. Linking a staff record to the login supplies
its branch boundary. See [User access and branch restrictions](docs/ACCESS_CONTROL.md)
and [Student lifecycle and schedule forecast](docs/STUDENT_LIFECYCLE_AND_SCHEDULES.md).

## Quality checks

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

The complete local verification run is green: Django ran **287 tests** covering
models, validation, permissions, branch isolation, schedule projection,
attendance, progress, fee workflows, reports, audit events, backups, security
hardening, desktop-control helpers, offline recovery/rollback, and an end-to-end
student lifecycle. One database-locking test is
skipped on SQLite because that backend does not implement `SELECT FOR UPDATE`.

GitHub Actions repeats the checks on supported Python versions for every push
to `main` and for every pull request.

## Security-minded design

- Production mode fails closed when its secret, debug, or host configuration is unsafe.
- CSRF protection, secure session settings, optional HTTPS/HSTS controls, and deployment checks are enabled through Django.
- Uploaded profile photos pass server-side image validation and are never exposed as a public media directory.
- Operational users are limited by both model permission and linked branch.
- Attendance, progress, payments, and important account changes produce audit events.
- Issued payments and sensitive history use application-level immutability and correction/void workflows.
- SQLite backups use the online backup API and can be verified through an isolated restore drill.

See [Security policy](SECURITY.md) before reporting a vulnerability or handling
real student data. These controls support safer operation, but deployment owners
must still provide HTTPS, host hardening, access review, and tested off-server
backups.

## Project structure

```text
config/       Django settings, root URLs, WSGI, and ASGI
core/         branches, dashboard, bootstrap, backup, and shared utilities
students/     student categories and master records
staff/        staff profiles and account-link safeguards
academics/    courses, ordered modules, and topics
enrollments/  enrollments, schedules, templates, and exceptions
attendance/   daily attendance, time segments, topics, and corrections
progress/     topic progress and training-hour calculations
fees/         fee accounts, installments, payments, receipts, and reports
audit/        append-only application audit events
reports/      filtered operational reports and CSV exports
templates/    shared layout, authentication, and error pages
static/       authored CSS and JavaScript
deploy/       validated Windows Waitress launcher
tools/        Tkinter control panel and shared server runner
docs/         architecture, configuration, deployment, backup, and publishing guides
```

Read [Architecture](docs/ARCHITECTURE.md) for the domain boundaries and request
flow. The detailed original requirements are also available as a
[Markdown project specification](project%20document/Institute_Management_System_Codex_Spec.md).

## Operations documentation

- [Configuration reference](docs/CONFIGURATION.md)
- [Windows deployment runbook](docs/WINDOWS_DEPLOYMENT.md)
- [Backup, restore drill, and recovery guide](docs/BACKUP_AND_RESTORE.md)
- [Tkinter Server Control Panel](docs/SERVER_CONTROL_PANEL.md)
- [Architecture and design decisions](docs/ARCHITECTURE.md)
- [GitHub publishing checklist](docs/GITHUB_PUBLISHING.md)

## Version 1 boundary

Version 1 deliberately focuses on the student learning and fee lifecycle.
Staff attendance, fixed batches, payroll, exams, generated certificates,
student/parent portals, messaging, online payments, and a public API are not
implemented. Certificate fields track issue status and identifiers; they do not
generate certificate files.

Potential future work includes PostgreSQL deployment, richer demo tooling,
certificate generation, portals, messaging, payments, and API integrations.
These are roadmap ideas, not claims about the current release.

## Contributing

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), follow
the [Code of Conduct](CODE_OF_CONDUCT.md), and never attach real student,
attendance, or payment data to an issue or pull request.

## Author

Designed and developed by **Krishnakumar G**.

If this project helps your institute or inspires your own Django work, consider
starring the repository and sharing constructive feedback through GitHub issues.

## License

Released under the [MIT License](LICENSE). Review the license terms before
publishing or redistributing the software.
