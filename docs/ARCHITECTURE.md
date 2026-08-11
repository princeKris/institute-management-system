# Architecture

## Overview

The Institute Management System is a server-rendered Django application designed
for a single Windows or cross-platform application server. It favors explicit
domain apps and service functions over a separate API or frontend build system.

```mermaid
flowchart LR
    Browser[Browser] --> URLs[Django URL routing]
    URLs --> Views[Views and forms]
    Views --> Access[Permissions and branch scope]
    Views --> Services[Domain services]
    Services --> ORM[Django ORM]
    ORM --> DB[(SQLite)]
    Services --> Audit[Audit events]
    Views --> Templates[Server-rendered templates]
    Templates --> Browser
```

## Domain modules

| App | Responsibility |
|---|---|
| `core` | Branches, dashboard, common model utilities, bootstrap, protected media, backup, and restore verification. |
| `students` | Categories, student master records, stable student codes, photos, and profile views. |
| `staff` | Staff profiles, branch assignment, optional login links, and safe account deactivation. |
| `academics` | Course catalogue, planned hours/fees, ordered modules, and ordered topics. |
| `enrollments` | Course participation, fee snapshots, recurring schedules, templates, exceptions, completion, and certificate metadata. |
| `attendance` | Expected and walk-in attendance, daily records, multiple time segments, covered topics, and corrections. |
| `progress` | Per-enrollment topic status, independent academic percentage, attended hours, and completion review. |
| `fees` | Fee accounts, installments, due classification, receipt-numbered payments, allocation, balances, and voiding. |
| `reports` | Branch-scoped operational reports and CSV exports. |
| `audit` | Append-only application audit events with actor, object identity, and before/after snapshots. |

## Enrollment-first data model

The student is a person-level record. Course-specific history begins at the
enrollment, which prevents one schedule, progress percentage, or fee balance
from overwriting another course's state.

```mermaid
erDiagram
    BRANCH ||--o{ STUDENT : owns
    BRANCH ||--o{ STAFF : employs
    STUDENT ||--o{ ENROLLMENT : has
    COURSE ||--o{ ENROLLMENT : selected_for
    COURSE ||--o{ COURSE_MODULE : contains
    COURSE_MODULE ||--o{ COURSE_TOPIC : contains
    ENROLLMENT ||--o{ STUDENT_SCHEDULE : schedules
    ENROLLMENT ||--o{ SCHEDULE_EXCEPTION : adjusts
    ENROLLMENT ||--o{ ATTENDANCE_RECORD : records
    ATTENDANCE_RECORD ||--o{ ATTENDANCE_SEGMENT : measures
    ATTENDANCE_RECORD ||--o{ ATTENDANCE_TOPIC : covers
    ENROLLMENT ||--o{ ENROLLMENT_TOPIC_PROGRESS : tracks
    ENROLLMENT ||--|| FEE_ACCOUNT : prices
    FEE_ACCOUNT ||--o{ FEE_INSTALLMENT : plans
    FEE_ACCOUNT ||--o{ PAYMENT : receives
```

## Access-control flow

An operational request passes through several boundaries:

1. Django authentication redirects anonymous users to login.
2. Model or custom permissions decide whether the user may perform the action.
3. Operational role membership resolves the branch linked to the user's staff profile.
4. Querysets and form choices are reduced to that branch.
5. Direct-object lookups return not found when an object is outside the allowed scope.
6. Sensitive mutations call a domain service and append an audit event.

The Super Administrator baseline remains global. Built-in operational groups
and the zero-permission Branch Restricted marker resolve through the linked
Staff profile. Directly assigned permissions or custom groups without that
marker retain the explicitly implemented legacy global-access rule.

## Historical integrity

The system intentionally avoids hard deletion for important operational history.

- Student, staff, course, schedule, and enrollment lifecycle changes use active/status fields.
- Attendance corrections require reasons and retain schedule/time context.
- Enrollment fee terms are snapshotted so later course-price changes do not rewrite history.
- Issued payment records cannot be edited or deleted through normal workflows;
  voiding records the reason and restores calculated balances.
- Audit events are read-only through public model/admin APIs.

These are application and database workflow controls, not cryptographic
immutability. Database administrators still control the underlying SQLite file,
which is why server access, off-server backups, and access review remain essential.

## Static files and protected media

Authored CSS and JavaScript live in `static/`. Production collection writes
hashed and compressed files to ignored `staticfiles/`, which WhiteNoise serves.

Uploaded photos live in ignored `media/`, but the project does not expose that
directory publicly. Requests pass through an authenticated Django view that
checks the relevant model permission and branch scope.

## Deployment boundary

Version 1 targets a small, single-server institute deployment. SQLite simplifies
installation and consistent backup, while Waitress provides a Windows-friendly
WSGI server. A reviewed reverse proxy must terminate HTTPS. Move to PostgreSQL or
another server database before write concurrency, availability, or horizontal
scaling needs outgrow the single-server design.
