# User access and branch restrictions

The application uses two independent controls on every operational request:

1. Django permissions decide which pages and actions a login may use.
2. Branch scope decides which records that login may see or change.

Hiding a menu link is only a convenience. Views and object lookups enforce the
permission and branch boundary again on the server.

## Create a normal restricted login

Sign in with a trusted superuser, open **User access** in the sidebar (or
`/admin/auth/user/`), and create a user with these settings:

- **Active:** enabled.
- **Superuser:** disabled. A superuser bypasses every permission and branch rule.
- **Staff status:** enable only if the person must enter Django admin.
- Use a unique login and a strong temporary password.

Then create or edit the person's Staff record, link its **User** field to that
login, and select the correct branch. A built-in operational login without a
linked Staff record fails closed and sees no branch data.

Finally assign one built-in role:

| Group | Baseline access |
|---|---|
| Super Administrator | Global operational, account, report, and audit access. |
| Branch Administrator | Broad operational access inside the linked branch. |
| Receptionist | Admissions, schedules, attendance, and student records. |
| Trainer | Course, attendance, progress, and related reports. |
| Accountant | Fee accounts, installments, collections, voids, and fee reports. |

Test the new login in a private browser window before handing it over. Check a
permitted page, a forbidden page, and a record from another branch.

## Create a custom branch-restricted role

Django permissions are additive: groups and direct user permissions can grant
access, but there is no per-user "deny" that subtracts another group permission.

For a custom role such as **Fee Collector Without Void**:

1. Create a functional group in `/admin/auth/group/` and assign only the needed permissions.
2. Add the user to that functional group.
3. Also add the user to the zero-permission **Branch Restricted** group.
4. Link the user to a Staff record in the intended branch.

The Branch Restricted group supplies only the data boundary. It grants no page
or action by itself. A custom group or direct permissions without this marker
retains the project's legacy global scope, so do not omit the marker for a
branch employee.

Common permission combinations are:

| Capability | Permissions required |
|---|---|
| View students | `students.view_student` |
| Add or edit students | View plus `students.add_student` or `students.change_student` |
| View / add / edit enrollments | The matching `enrollments.*_enrollment` permission |
| Check in attendance | View attendance, add/change attendance record, and add attendance segment |
| Check out attendance | `attendance.change_attendancesegment` |
| Collect a payment | `fees.view_feeaccount` and `fees.add_payment` |
| Void a payment | `fees.view_payment` and `fees.void_payment` |
| Edit installment plans | View fee account plus add/change fee installment as applicable |
| Collection report | `fees.view_payment` and `fees.view_fee_reports` |
| Student / attendance / progress / fee reports | The matching custom `reports.view_*_reports` permission |
| Audit log | `audit.view_auditlog`; reserve this for trusted global users |

## Bootstrap behavior

`python manage.py bootstrap_institute` is safe to rerun, but it deliberately
resets every built-in group's permissions to the checked-in baseline. This also
keeps Branch Restricted at zero permissions. Put local variations in separate
custom groups or direct user permissions; the command does not change those.

Keep at least one protected superuser account for emergency administration, but
do not use that account to test whether restrictions work.

