# Student lifecycle, course lifecycle, and schedule forecast

## Student status and enrollment status are different

A Student is one master record for a person. Its status controls whether that
person participates in current operations:

- **Active:** available for new enrollments and schedule-based operations.
- **Inactive:** temporarily removed from schedule projections without deleting history.
- **Completed:** the person's overall institute record is finished.
- **Archived:** retained as history outside normal operations.

An Enrollment is one student's participation in one course. A student can have
multiple enrollments at the same time, so each course has its own state:

- **Active:** ongoing course.
- **On hold:** paused course.
- **Completed:** finished course with a completion date.
- **Discontinued / Cancelled:** closed while retaining history.

Finishing one course does not finish another course and does not automatically
mark the Student master record completed. The application prevents changing a
Student to Completed while an Active or On-hold enrollment still exists.

The enrollment register therefore opens on **Ongoing** and has separate
**On hold**, **Completed**, **Closed**, and **All** tabs. A student profile also
renders ongoing, completed, and closed course tables independently, with each
historical section paginated.

## What Schedule forecast means

The page formerly labelled Expected Today is now **Schedule forecast** because
it accepts any date and describes plans, not actual attendance.

A row appears only when all of the following are true for the selected date:

- the Student master record is Active;
- the Enrollment is Active and has already reached its joining date;
- an active recurring schedule matches the weekday and effective date range,
  or an active rescheduled/extra exception targets that date.

A cancellation removes one recurring occurrence. A reschedule removes the
original occurrence and creates a row on the target date. An extra session adds
one row. An unscheduled walk-in is intentionally absent.

The page shows separate totals for time-slot sessions, course enrollments, and
unique students. Those numbers can differ when one student has several courses
or one enrollment has multiple time slots. Results are paginated at 25 rows.

Use **Today's attendance** for actual arrival status, check-in, check-out,
leave/absence states, and walk-ins. Schedule forecast is a current operational
projection; it is not a frozen historical attendance record.

## Large-directory behavior

- Main student/enrollment/progress/fee/attendance/audit registers are paginated.
- Report result tables are paginated independently while CSV exports retain the full filtered set.
- Today's attendance bounds expected, currently-in, and completed sections with pagination.
- Adding an enrollment starts with a server-side student search and loads 20 students per page instead of placing the entire directory in one HTML select.
- Schedule lookup columns have database indexes, and progress summaries are calculated in grouped queries for each visible page.
- Responsive table containers scroll horizontally on narrow screens instead of expanding the page.

Pagination controls browser and request size. SQLite remains intended for the
single-server/LAN deployment; many simultaneous writers require a future
PostgreSQL deployment and corresponding backup/recovery changes.

