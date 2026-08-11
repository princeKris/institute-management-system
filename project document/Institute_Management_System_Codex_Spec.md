# Computer Education Institute Management System
## Project Requirements, Technical Specification and Codex Implementation Brief

**Document version:** 1.0  
**Date:** 07 August 2026  
**Purpose:** A single source of truth for institute stakeholders, the developer, and AI coding agents such as Codex.

---

## 1. Executive Summary

The project will replace the institute's manual student register, theory attendance register, fee records, course progress notes, and basic staff records with a browser-based Django application that can be used from multiple computers connected to the same local network.

The most important business requirement is **flexible student timing**. The institute does not operate only with fixed batches. A student may attend Monday-Friday for two hours per day, only on Saturday for six or seven hours, or follow another custom arrangement. Therefore the system must be **enrollment-centric and schedule-flexible**, not batch-centric.

The first release will include Student Management, Student Categories, Course Management, Enrollment Management, Flexible Schedules, Attendance, Individual Syllabus Progress, Fee Management, Staff CRUD, Reports, Authentication/Permissions, Audit Logs, Branch readiness, and Backup support.

**Staff attendance is explicitly out of scope for Version 1.** The architecture must allow it to be added later without redesigning the Staff model.

---

## 2. Project Vision

Create a practical Institute Management System that:

- matches the institute's current flexible learning model;
- reduces handwritten registers and repeated data entry;
- lets reception, trainers, accounts staff, and management access the same data from different PCs on the same network;
- provides accurate attendance, fee balance, course progress, and student history;
- remains simple enough for non-technical staff to use;
- is designed so SQLite can be used initially while migration to PostgreSQL/MySQL remains straightforward;
- supports future expansion such as multiple branches, QR/biometric attendance, notifications, staff attendance, student login, online payments, and cloud deployment.

---

## 3. Current Manual Process to Digitize

The current paper-based process contains information such as:

- Student reference number, name, address, course, course type, duration, timing, date of joining, end date and photo.
- Module/book records, dates, exam dates, marks, ID-card details and certificate details.
- Theory attendance fields including date, student name, reference number, course, timing, ongoing syllabus, topics covered today, course/module dates and signatures.
- Separate or handwritten tracking for fees, course progress, schedules and staff information.

### Problems with the current method

1. The same student information may be written in multiple registers.
2. Searching previous records is slow.
3. Fee balance and attendance percentage require manual calculation.
4. Individual syllabus progress is difficult to see quickly.
5. Flexible schedules make a traditional fixed-batch register difficult to maintain.
6. Corrections can be hard to audit.
7. Management cannot see live totals such as students expected today, students currently attending, pending fees or course completion status.
8. Paper records are vulnerable to damage, loss and inconsistent handwriting.

---

## 4. Key Design Principle

The system must follow this relationship:

```text
Student
  -> Enrollment
      -> Course
      -> Flexible Schedule
      -> Attendance
      -> Individual Topic Progress
      -> Fee Account / Payments
```

It must **not** assume:

```text
Course -> Fixed Batch -> Students
```

Groups/batches can be added later as an optional convenience, but an enrollment must work without a batch.

---

## 5. Student Categories

Student categories must be configurable database records, not hard-coded values.

Initial seed categories:

- School Student
- College Student
- Job Seeker
- Working Professional / Career Switcher
- Homemaker
- Other

Administrators must be able to add, edit, deactivate and reactivate categories without changing source code.

---

## 6. Version 1 Scope

### Included

1. Dashboard
2. Student CRUD and student profile
3. Student category management
4. Course, module and topic management
5. Student enrollment into one or more courses
6. Flexible recurring schedules and one-off schedule changes
7. Daily expected-student view
8. Attendance with check-in/check-out
9. Individual topic/syllabus progress
10. Fee structure, discounts, installments, payments, receipts and balance
11. Staff CRUD and staff-to-user account link
12. Authentication, roles and permissions
13. Reports and filters
14. Audit logs for important changes
15. Branch-ready data model
16. Backup and restore procedure
17. LAN deployment

### Explicitly excluded from Version 1

- Staff attendance
- Payroll or salary management
- Biometric attendance
- QR attendance
- Student/parent mobile app
- Student login portal
- Online payment gateway
- WhatsApp/SMS automation
- Full certificate generation engine
- Hostel, inventory or transport management

The excluded items are future features, not rejected ideas.

---

## 7. User Roles and Permissions

### Super Administrator
Full access to settings, users, staff, students, courses, enrollments, attendance, fees, reports and audit logs.

### Branch Administrator / Manager
Operational access for the assigned branch. Can manage students, courses, enrollments, attendance, fees, staff and reports.

### Receptionist / Counsellor
Can create and edit students, create enrollments, manage schedules, view course information, search records, and optionally record fee collections depending on permission.

### Trainer
Can view assigned/accessible students, take attendance, check students in/out, record topics covered, update syllabus progress and add training notes. Trainer access to fee information should be disabled by default.

### Accountant
Can view students and enrollments required for fee work, create payments, view outstanding balances and financial reports. No course-progress editing.

Use Django Groups and Permissions so permissions can be adjusted without rewriting business logic.

---

## 8. Functional Requirements

### 8.1 Dashboard

- FR-DASH-001: Show active student count.
- FR-DASH-002: Show students expected today based on recurring schedules and schedule exceptions.
- FR-DASH-003: Show students currently checked in.
- FR-DASH-004: Show completed attendance sessions today.
- FR-DASH-005: Show students expected but not yet arrived.
- FR-DASH-006: Show new admissions/enrollments for the selected period.
- FR-DASH-007: Show today's fee collection.
- FR-DASH-008: Show total outstanding fees.
- FR-DASH-009: Show courses/enrollments nearing completion.
- FR-DASH-010: Allow filtering by branch when multiple branches exist.

### 8.2 Student Management

- FR-STU-001: Create a student with an automatically generated unique student code.
- FR-STU-002: Store name, date of birth, gender, phones, email, address, qualification, school/college, company/occupation, guardian details, category, photo, branch, joining date and status.
- FR-STU-003: Search by name, student code, reference number and phone number.
- FR-STU-004: Filter by category, branch, status, course, trainer, schedule day and fee status.
- FR-STU-005: Show a single student profile containing all enrollments, attendance, progress and fees.
- FR-STU-006: Allow a student to have multiple course enrollments over time.
- FR-STU-007: Deactivate/archive rather than permanently delete important student history.

### 8.3 Course Management

- FR-CRS-001: CRUD courses.
- FR-CRS-002: Store course code, name, description, approximate duration, planned training hours, default fee and active status.
- FR-CRS-003: Each course contains ordered modules.
- FR-CRS-004: Each module contains ordered topics.
- FR-CRS-005: Allow course/module/topic reordering through a sequence number.
- FR-CRS-006: Deactivating a course must not remove historical enrollments.

### 8.4 Enrollment Management

- FR-ENR-001: A student can enroll in multiple courses.
- FR-ENR-002: Enrollment stores joining date, expected completion date if used, status, agreed course fee, discount, final fee and primary trainer.
- FR-ENR-003: Enrollment status choices include Active, Completed, On Hold, Discontinued and Cancelled.
- FR-ENR-004: Historical enrollment pricing must remain unchanged if the course's default fee changes later.
- FR-ENR-005: Enrollment is the parent context for schedules, attendance, progress and fees.

### 8.5 Flexible Schedule Management

- FR-SCH-001: An enrollment can have zero, one or many recurring schedule rows.
- FR-SCH-002: Each recurring row stores day of week, start time, end time, effective-from date, optional effective-until date and active status.
- FR-SCH-003: Example supported schedule: Monday-Friday 10:00 AM-12:00 PM.
- FR-SCH-004: Example supported schedule: Saturday 10:00 AM-5:00 PM.
- FR-SCH-005: Different days may have different times.
- FR-SCH-006: Zero recurring rows means the enrollment may operate on an ad-hoc/walk-in basis.
- FR-SCH-007: Support one-off exceptions such as reschedule, cancellation or extra session without editing the permanent schedule.
- FR-SCH-008: Provide reusable schedule templates as a convenience, but templates must never be mandatory.

### 8.6 Attendance Management

- FR-ATT-001: Show today's expected students from active schedules.
- FR-ATT-002: Allow walk-in attendance even when the student is not scheduled that day.
- FR-ATT-003: Search a student by code/name/phone/reference and check in.
- FR-ATT-004: Record check-in and check-out time.
- FR-ATT-005: Store attendance status such as Present, Absent, Late, Leave, Cancelled or Holiday as applicable.
- FR-ATT-006: Store the scheduled time snapshot so historical reports remain correct after schedule changes.
- FR-ATT-007: Support multiple attendance time segments in one day in the data model, even if the first UI normally uses one segment.
- FR-ATT-008: Store the actual trainer for a session/segment.
- FR-ATT-009: Calculate attended duration from check-in/check-out.
- FR-ATT-010: Prevent invalid check-out earlier than check-in.
- FR-ATT-011: Allow controlled corrections, with every important correction written to the audit log.
- FR-ATT-012: Provide daily, monthly, student-wise and course-wise attendance reports.

### 8.7 Individual Course Progress

- FR-PRG-001: Track progress by enrollment and topic, not only by batch.
- FR-PRG-002: Topic status choices: Not Started, In Progress, Completed, Revisit Required.
- FR-PRG-003: Trainer can record topics covered during attendance/training.
- FR-PRG-004: Store completion date, trainer and notes for topic progress.
- FR-PRG-005: Calculate academic progress from completed topics.
- FR-PRG-006: Calculate attended training hours separately from academic progress.
- FR-PRG-007: Never assume 50% attendance hours means 50% syllabus completion.

### 8.8 Fee Management

- FR-FEE-001: Create one fee account per enrollment.
- FR-FEE-002: Store agreed fee, discount and final fee.
- FR-FEE-003: Support optional installment plans.
- FR-FEE-004: Record payment date, amount, mode, reference number, received-by user and notes.
- FR-FEE-005: Generate a unique receipt number.
- FR-FEE-006: Calculate total paid and current balance automatically.
- FR-FEE-007: Show paid, partially paid, due today, due soon and overdue filters.
- FR-FEE-008: Do not hard-delete financial transactions after issue. Use Void/Cancelled status with reason and audit history.
- FR-FEE-009: Prevent negative payment amounts.
- FR-FEE-010: By default prevent a payment larger than the outstanding balance unless an explicit overpayment policy is introduced later.
- FR-FEE-011: Provide collection and outstanding-fee reports by day/month/course/category/branch.

### 8.9 Staff Management

- FR-STF-001: Staff CRUD for staff code, name, contact, address, designation, joining date, qualification, specialization, photo, branch and status.
- FR-STF-002: Link a staff record to an optional Django user account.
- FR-STF-003: Allow deactivation without deleting historical trainer references.
- FR-STF-004: Staff attendance must NOT be implemented in Version 1.
- FR-STF-005: The Staff model must remain clean enough for a future StaffAttendance table to be added later.

### 8.10 Reports

Minimum reports:

- Student master list
- Active/inactive/completed students
- Category-wise student report
- Course-wise enrollment report
- Trainer-wise active students
- Today's expected students
- Daily attendance
- Monthly student attendance
- Attendance hours report
- Individual syllabus progress report
- Course completion report
- Daily fee collection
- Monthly fee collection
- Outstanding fee report
- Payment history
- Admission/enrollment report

Export to CSV/Excel can be included after the core report screens work.

### 8.11 Audit Log

Audit at minimum:

- student creation and important edits;
- enrollment status change;
- schedule change;
- attendance correction;
- progress correction;
- payment creation;
- payment void/cancellation;
- staff/user permission changes.

Store user, action, object type, object ID, timestamp and a useful before/after or description payload.

---

## 9. Core Business Workflows

### 9.1 New Admission

1. Search phone/name/reference to avoid duplicate students.
2. Create or open Student.
3. Select student category.
4. Create Course Enrollment.
5. Capture agreed fee and discount.
6. Assign primary trainer if known.
7. Configure flexible recurring schedule or leave as ad-hoc.
8. Optionally define installment plan.
9. Record initial payment if received.
10. Student appears in relevant dashboard and reports.

### 9.2 Daily Attendance

1. User opens Today's Attendance.
2. System shows students expected today by time.
3. Staff/trainer checks in a student.
4. System records actual time.
5. Trainer may be selected/confirmed.
6. At or after training, trainer records topics covered and updates progress.
7. Student is checked out.
8. Duration is calculated.
9. At day end, expected-but-not-attended records may be marked absent according to institute policy.

### 9.3 One-Off Schedule Change

1. Open enrollment schedule.
2. Create Schedule Exception for a date.
3. Choose type: Rescheduled, Cancelled, Extra Session.
4. If rescheduled/extra, enter new start/end time.
5. Permanent recurring schedule remains unchanged.

### 9.4 Fee Collection

1. Search student.
2. Open the correct enrollment.
3. Review fee summary and outstanding balance.
4. Enter amount, date, mode and reference.
5. Save payment.
6. Generate receipt number.
7. Update paid/balance totals immediately.
8. If an error is later found, void rather than delete the payment.

### 9.5 Course Completion

1. Review topic completion and attendance hours.
2. Trainer/manager confirms required work is complete.
3. Enrollment status changes to Completed.
4. Completion date is stored.
5. Certificate status/details may be recorded.
6. Student remains searchable with full history.

---

## 10. Data Model Specification

### Branch
- id
- branch_code (unique)
- branch_name
- address
- phone
- email
- is_active
- created_at / updated_at

Create this from the beginning even if there is only one branch. Default the current branch in forms so it does not complicate Version 1.

### StudentCategory
- id
- name (unique)
- description
- is_active
- created_at / updated_at

### Student
- id
- student_code (unique, system generated)
- reference_number (optional/manual legacy reference)
- first_name
- last_name
- date_of_birth
- gender
- phone
- alternate_phone
- email
- address_line_1 / address_line_2
- city / state / pincode
- category (FK StudentCategory)
- qualification
- institution_name (school/college)
- company_name
- occupation
- guardian_name
- guardian_phone
- photo
- branch (FK Branch)
- joining_date
- status
- notes
- created_at / updated_at

### Staff
- id
- staff_code (unique)
- user (optional OneToOne to Django User)
- first_name / last_name
- phone / email
- address
- designation
- joining_date
- qualification
- specialization
- photo
- branch
- status
- created_at / updated_at

**No staff-attendance field belongs in this table.**

### Course
- id
- course_code (unique)
- name
- description
- approximate_duration_text or months (optional)
- planned_training_hours (nullable decimal/integer)
- default_fee
- is_active
- created_at / updated_at

### CourseModule
- id
- course (FK)
- title
- description
- sequence
- is_active

### CourseTopic
- id
- module (FK)
- title
- description
- sequence
- estimated_hours (optional)
- is_active

### Enrollment
- id
- enrollment_code (unique)
- student (FK)
- course (FK)
- branch (FK)
- join_date
- expected_completion_date (optional)
- completion_date (optional)
- primary_trainer (nullable FK Staff)
- status
- agreed_fee
- discount_amount
- final_fee
- notes
- created_at / updated_at

Validation: final_fee = agreed_fee - discount_amount unless an explicit adjustment mechanism is introduced.

### StudentSchedule
- id
- enrollment (FK)
- day_of_week
- start_time
- end_time
- effective_from
- effective_until (nullable)
- is_active
- notes

Validation: end_time must be later than start_time.

### ScheduleException
- id
- enrollment (FK)
- original_date / target_date as needed
- exception_type: RESCHEDULED / CANCELLED / EXTRA
- new_start_time (nullable)
- new_end_time (nullable)
- reason
- created_by
- created_at

### AttendanceRecord
- id
- enrollment (FK)
- date
- status
- scheduled_start_snapshot (nullable)
- scheduled_end_snapshot (nullable)
- source: SCHEDULED / WALK_IN / EXTRA / RESCHEDULED
- notes
- created_by
- created_at / updated_at

Recommended unique constraint: one AttendanceRecord per enrollment per date. Multiple check-in periods are stored as child segments.

### AttendanceSegment
- id
- attendance_record (FK)
- check_in
- check_out (nullable until student leaves)
- trainer (nullable FK Staff)
- notes

Computed duration = sum of valid segments for the AttendanceRecord.

### AttendanceTopic
- id
- attendance_record or attendance_segment (choose one consistent approach)
- topic (FK CourseTopic)
- coverage_status / notes

Prefer linking to AttendanceRecord for a simpler Version 1 unless per-segment trainer/topic detail is required.

### EnrollmentTopicProgress
- id
- enrollment (FK)
- topic (FK CourseTopic)
- status
- started_at
- completed_at
- last_trainer (nullable FK Staff)
- notes
- updated_at

Unique constraint: enrollment + topic.

### FeeAccount
- id
- enrollment (OneToOne)
- agreed_fee
- discount_amount
- final_fee
- created_at / updated_at

Avoid storing paid_total and balance as independently editable values. Calculate from valid payments, or maintain a carefully controlled cached value.

### FeeInstallment
- id
- fee_account (FK)
- title / installment_number
- due_date
- amount
- notes
- status may be computed or stored carefully

### Payment
- id
- fee_account (FK)
- receipt_number (unique)
- payment_date
- amount
- payment_mode: CASH / UPI / BANK_TRANSFER / CARD / OTHER
- reference_number
- received_by (FK User/Staff as appropriate)
- status: ACTIVE / VOID
- void_reason
- voided_by
- voided_at
- notes
- created_at

### AuditLog
- id
- user
- action
- object_type
- object_id
- description
- before_data (JSON/text)
- after_data (JSON/text)
- created_at

---

## 11. Important Business Rules

1. A Student is a person; a Course Enrollment is the student's participation in a specific course.
2. Course, fee, schedule, attendance and progress history must be attached to Enrollment, not directly to Student.
3. A student's preferred schedule is not the same as actual attendance.
4. A schedule change for one day must not overwrite the recurring schedule.
5. Walk-in/ad-hoc attendance must be permitted.
6. Batch/group membership must never be mandatory.
7. Individual syllabus progress is independent of attendance-hour progress.
8. Course default fee changes must not change historical enrollment fees.
9. Important historical records should be deactivated/voided, not hard-deleted.
10. Staff attendance is not part of Version 1.
11. All money must use Decimal, never floating-point.
12. Store datetimes timezone-aware. Application timezone: Asia/Kolkata.
13. Display dates to users in a familiar format such as DD-MM-YYYY while storing proper date/datetime values.
14. Use database constraints and form/model validation for uniqueness and invalid ranges.
15. Use transactions for payment and other multi-step financial writes.

---

## 12. Navigation / Screen Map

```text
Dashboard

Students
  - All Students
  - Add Student
  - Student Categories
  - Student Profile

Academics
  - Courses
  - Modules
  - Topics
  - Enrollments

Schedules
  - Student Schedules
  - Schedule Exceptions
  - Today's Expected Students

Attendance
  - Today's Attendance
  - Check In / Check Out
  - Attendance History
  - Attendance Reports

Progress
  - Student Course Progress
  - Topic Progress
  - Completion Review

Fees
  - Fee Accounts
  - Collect Payment
  - Installment Plans
  - Payment History
  - Outstanding Fees
  - Fee Reports

Staff
  - Staff List
  - Add/Edit Staff

Reports
  - Student Reports
  - Attendance Reports
  - Progress Reports
  - Fee Reports

Administration
  - Users / Roles
  - Branches
  - Audit Logs
  - System Settings
  - Backup Information
```

---

## 13. Suggested Student Profile Screen

The profile should act as the main digital replacement for the paper student register.

Header:
- Photo
- Student code/reference number
- Name
- Category
- Contact
- Status

Tabs/sections:
1. Personal Details
2. Enrollments
3. Schedule
4. Attendance
5. Course Progress
6. Fees
7. Notes / Documents
8. Certificate Status (simple tracking initially)

Each enrollment card should show course, join date, primary trainer, schedule summary, training hours, syllabus progress, fee paid and balance.

---

## 14. Technical Architecture

### Frontend
- Django Templates
- HTML5
- CSS3
- Vanilla JavaScript
- Bootstrap 5 may be used for responsive UI, preferably served locally for LAN reliability.

### Backend
- Python
- Django using the ORM, forms, authentication, permissions and server-side validation.

### Database
- Version 1: SQLite on the server PC.
- Do not allow client PCs to open the SQLite file directly.
- All client access goes through the Django web application.
- Keep models database-portable so migration to PostgreSQL/MySQL is possible later.

### Media
- Student/staff photos and generated documents stored in a controlled media directory outside source control.

### Network
- One server PC hosts the application.
- Other institute PCs access it using a browser over LAN/Wi-Fi.
- Use a stable IP address or DHCP reservation for the server PC.

### Production process
- Django `runserver` is development-only.
- For a Windows LAN deployment, use a production WSGI server such as Waitress and a proper static/media serving approach.
- Configure `ALLOWED_HOSTS`, environment variables and firewall rules correctly.

---

## 15. Security Requirements

- Login required for every operational page.
- Django password hashing; never store plaintext passwords.
- Role-based least-privilege permissions.
- CSRF protection enabled.
- Server-side validation for every write.
- Do not trust JavaScript-only validation.
- Secrets and environment-specific settings stored outside source control.
- Restrict uploaded file types and sizes.
- Audit financial and attendance corrections.
- Session timeout policy configurable.
- Disable/deactivate users immediately when staff leave.
- Optional: record last login and failed login information according to institute policy.

---

## 16. Backup and Recovery

Minimum operational requirement:

1. Daily backup of the database.
2. Daily or scheduled backup of uploaded media.
3. Store at least one copy outside the server PC.
4. Use timestamped backup folders/files.
5. Keep a reasonable retention policy, for example daily + weekly copies.
6. Test restore periodically; an untested backup is not a recovery plan.
7. Record backup procedure in a simple administrator guide.

For SQLite, use a safe database backup/copy mechanism while avoiding unsafe copies during active writes. Prefer Django/SQLite backup tooling or controlled application downtime for a file copy.

---

## 17. Scalability and Future Readiness

The Version 1 design must allow the following without fundamental rewrites:

- PostgreSQL or MySQL database migration
- Multiple branches
- Optional learning groups/batches
- Staff attendance
- QR/biometric attendance
- Student portal
- Parent portal
- Certificate generation
- Exams and marks
- WhatsApp/SMS reminders
- Online payment gateway
- Cloud hosting
- Mobile application using an API layer

Avoid premature implementation of these features, but do not encode assumptions that block them.

---

## 18. Development Phases

### Phase 0 - Foundation
- Create repository and Django project.
- Environment configuration.
- Base templates, navigation, login/logout.
- Branch model.
- Django groups/permissions.
- Common timestamps and utility helpers.

### Phase 1 - Master Data
- StudentCategory CRUD.
- Student CRUD/search/profile.
- Staff CRUD.
- Course/Module/Topic CRUD.

### Phase 2 - Enrollment and Scheduling
- Enrollment CRUD.
- Fee snapshot at enrollment.
- Primary trainer.
- Recurring schedules.
- Schedule exceptions.
- Today's expected students query.

### Phase 3 - Attendance and Progress
- Check-in/check-out.
- Attendance records and segments.
- Walk-in support.
- Trainer/topic capture.
- Topic progress.
- Training-hours calculation.

### Phase 4 - Fees
- Fee accounts.
- Installments.
- Payment entry.
- Receipt numbers.
- Balance calculations.
- Void workflow.
- Fee reports.

### Phase 5 - Dashboard, Reports and Audit
- Dashboard cards and operational lists.
- Filters and report pages.
- Audit logs.
- CSV/Excel export where useful.

### Phase 6 - Deployment and Hardening
- Production settings.
- LAN deployment.
- Backups.
- Permission review.
- User acceptance testing.
- Data migration from selected paper/current records.

---

## 19. Acceptance Criteria

The first release is acceptable when all of the following are demonstrated:

1. A new student can be created and assigned a configurable student category.
2. The same student can enroll in two different courses without duplicate student profiles.
3. One enrollment can be configured Monday-Friday 10:00-12:00.
4. Another enrollment can be configured Saturday 10:00-17:00.
5. A student can attend on an unscheduled day as a walk-in.
6. A one-day schedule exception does not change the recurring schedule.
7. Reception/trainer can check a student in and out, and duration is calculated correctly.
8. Trainer can record topics covered and update individual course progress.
9. Training hours and syllabus percentage are shown separately.
10. Fee payment updates total paid and balance correctly.
11. A payment cannot be silently deleted; it can be voided with reason and audit entry.
12. Staff can be added/edited/deactivated, with no staff attendance screen in Version 1.
13. Role permissions prevent trainers from editing fee data by default.
14. Client PCs on the same network can access the server through a browser.
15. Backup and restore procedure is documented and tested.
16. Important attendance and fee corrections appear in the audit log.
17. Historical records remain valid after course fees or recurring schedules are changed.

---

## 20. Codex Implementation Instructions

The following instructions are intentionally direct so an AI coding agent can start implementation.

### 20.1 General Rules

- Build a server-rendered Django application first. Do not introduce React/Angular unless explicitly requested later.
- Use Django ORM and migrations; do not write application logic tied to SQLite-specific SQL.
- Use class-based or function-based views consistently; do not mix patterns without a reason.
- Use Django Forms/ModelForms for server-side validation.
- Use Django Groups/Permissions for roles.
- Use `DecimalField` for fees and monetary values.
- Use timezone-aware datetime handling with `TIME_ZONE = "Asia/Kolkata"` and `USE_TZ = True` unless deployment requirements dictate otherwise.
- Prefer soft deactivation/status changes over destructive deletion for Student, Staff, Course and Enrollment.
- Never hard-delete Payment records in normal UI.
- Add database constraints where appropriate.
- Write tests for business-critical rules before considering the module complete.
- Keep templates responsive and usable on 1366x768 desktop screens as a minimum target while also supporting tablets.
- Avoid fixed-batch assumptions in queries, models, views and template language.
- Do not implement staff attendance in Version 1.

### 20.2 Suggested Django App Layout

```text
institute_erp/
  manage.py
  config/
    settings.py
    urls.py
    wsgi.py

  core/
    models.py          # Branch, shared base models, settings helpers
    services.py

  accounts/
    urls.py
    views.py
    forms.py
    permissions.py

  students/
    models.py          # StudentCategory, Student
    forms.py
    views.py
    urls.py
    services.py
    tests/

  staff/
    models.py          # Staff only; NO StaffAttendance in V1
    forms.py
    views.py
    urls.py
    tests/

  academics/
    models.py          # Course, CourseModule, CourseTopic
    forms.py
    views.py
    urls.py
    tests/

  enrollments/
    models.py          # Enrollment, StudentSchedule, ScheduleException
    forms.py
    views.py
    urls.py
    services.py
    tests/

  attendance/
    models.py          # AttendanceRecord, AttendanceSegment, AttendanceTopic
    forms.py
    views.py
    urls.py
    services.py
    tests/

  progress/
    models.py          # EnrollmentTopicProgress
    forms.py
    views.py
    urls.py
    services.py
    tests/

  fees/
    models.py          # FeeAccount, FeeInstallment, Payment
    forms.py
    views.py
    urls.py
    services.py
    tests/

  audit/
    models.py
    services.py

  reports/
    urls.py
    views.py
    services.py

  templates/
  static/
  media/
```

This is a suggested structure, not a requirement to create empty apps/files without purpose. Keep domain boundaries clear.

### 20.3 Initial Seed Data

Create a data migration or management command that can seed:

Student categories:
- School Student
- College Student
- Job Seeker
- Working Professional / Career Switcher
- Homemaker
- Other

Django groups:
- Super Administrator
- Branch Administrator
- Receptionist
- Trainer
- Accountant

Create one initial Branch record through deployment setup, not by hard-coding a real branch name in source.

### 20.4 First Coding Milestone

Codex should first produce:

1. Django project bootstrapped and runnable.
2. Base layout and login/logout.
3. Branch, StudentCategory, Student, Staff, Course, CourseModule and CourseTopic models.
4. Migrations.
5. Django admin registrations.
6. Student category, student, staff and course CRUD pages.
7. Search/filter on student list.
8. Automated tests for unique codes and basic validation.
9. README with setup commands.

Do not start fee and attendance modules before the foundational models are stable.

### 20.5 Second Coding Milestone

Implement:

1. Enrollment.
2. Recurring StudentSchedule.
3. ScheduleException.
4. Enrollment profile/detail page.
5. Today's expected-students service/query.
6. Tests covering weekday and Saturday schedule examples, ad-hoc enrollment, effective date ranges and one-off rescheduling.

### 20.6 Third Coding Milestone

Implement attendance and progress with test cases covering:

- scheduled attendance;
- walk-in attendance;
- check-in/check-out validation;
- duration calculation;
- multiple segments in one day;
- trainer association;
- topic progress per enrollment;
- separation of hours percentage and syllabus percentage.

### 20.7 Fourth Coding Milestone

Implement fee management with tests covering:

- historical enrollment fee snapshot;
- discount calculation;
- installment plan;
- payment addition;
- balance calculation;
- receipt uniqueness;
- invalid/negative amounts;
- void workflow;
- permission restrictions.

### 20.8 Definition of Done for Every Feature

A feature is not complete until:

- model/migration changes are committed;
- server-side validation exists;
- permission checks exist;
- list/detail/create/edit UI is usable where applicable;
- success and error messages are clear;
- tests cover happy path and important edge cases;
- audit logging is added if the feature changes sensitive attendance or fee data;
- README/setup notes are updated when configuration changes;
- no staff-attendance feature is accidentally introduced.

---

## 21. Recommended Reporting/Calculation Definitions

### Training Hours
Sum completed AttendanceSegment durations for the selected enrollment, excluding void/cancelled records.

### Academic Progress Percentage
`completed active topics / total active topics in the enrolled course * 100`

Handle courses with zero topics gracefully and display "Not configured" instead of dividing by zero.

### Fee Paid
Sum ACTIVE Payment amounts for the fee account.

### Fee Balance
`final_fee - active_payment_total`

### Expected Today
An enrollment is expected on a date when an active recurring schedule applies to that weekday and effective-date range, modified by any ScheduleException for the date.

### Not Arrived
Expected today but no valid attendance check-in has been recorded yet, excluding approved cancellation/leave according to policy.

---

## 22. Data Import / Initial Digitization

Do not attempt to digitize every old paper record before the software is stable.

Recommended migration approach:

1. Build and test the system with sample records.
2. Enter active courses and syllabus structures.
3. Enter staff records.
4. Enter currently active students first.
5. Create their active enrollments, schedules and outstanding fee positions.
6. Add recent payment history if needed for reconciliation.
7. Add old/completed students later only if management requires historical search.
8. Reconcile totals against paper registers before declaring migration complete.

---

## 23. Risks and Controls

| Risk | Control |
|---|---|
| Server PC is switched off | Use a designated server PC and documented startup procedure |
| SQLite write contention grows | Keep ORM portable and migrate to PostgreSQL/MySQL when concurrent write usage increases |
| Incorrect fee edits | Role permissions, transaction validation, void workflow and audit logs |
| Wrong attendance correction | Permission restriction and audit log |
| Data loss | Daily database/media backup and periodic restore tests |
| Staff shares passwords | Individual accounts, password policy and training |
| Flexible schedules become inconsistent | Recurring schedule rows + exceptions + clear expected-today logic |
| Scope expands too quickly | Deliver by phases and keep future features out of V1 |

---

## 24. Final Project Boundary Statement

This application is an **Institute Management System / lightweight education ERP designed for flexible computer-training schedules**. Its central unit is the student's course enrollment, not a fixed batch. Version 1 focuses on student lifecycle, flexible attendance, individual course progress, fees, course data, staff master data and operational reporting. The architecture deliberately leaves room for future additions without forcing them into the first release.
