from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.access_roles import BRANCH_RESTRICTED_GROUP
from core.models import Branch
from students.models import StudentCategory


CATEGORY_NAMES = (
    "School Student",
    "College Student",
    "Job Seeker",
    "Working Professional / Career Switcher",
    "Homemaker",
    "Other",
)

GROUP_RULES = {
    BRANCH_RESTRICTED_GROUP: {
        # Scope marker for bespoke roles. Functional permissions are assigned
        # through a separate custom group or directly to the user.
        "permissions": set(),
    },
    "Super Administrator": {
        "apps": {
            "auth",
            "core",
            "students",
            "staff",
            "academics",
            "enrollments",
            "attendance",
            "progress",
            "fees",
            "audit",
            "reports",
        },
        "actions": {"add", "change", "delete", "view", "void"},
        "exclude_permissions": {
            "audit.add_auditlog",
            "audit.change_auditlog",
            "audit.delete_auditlog",
            "fees.change_payment",
            "fees.delete_payment",
        },
    },
    "Branch Administrator": {
        "apps": {
            "core",
            "students",
            "staff",
            "academics",
            "enrollments",
            "attendance",
            "progress",
            "fees",
            "reports",
        },
        "actions": {"add", "change", "view", "void"},
    },
    "Receptionist": {
        "permissions": {
            "students.add_student",
            "students.change_student",
            "students.view_student",
            "students.view_studentcategory",
            "staff.view_staff",
            "academics.view_course",
            "academics.view_coursemodule",
            "academics.view_coursetopic",
            "enrollments.add_enrollment",
            "enrollments.change_enrollment",
            "enrollments.view_enrollment",
            "enrollments.add_studentschedule",
            "enrollments.change_studentschedule",
            "enrollments.view_studentschedule",
            "enrollments.add_scheduleexception",
            "enrollments.change_scheduleexception",
            "enrollments.view_scheduleexception",
            "enrollments.view_scheduletemplate",
            "enrollments.view_scheduletemplaterow",
            "reports.view_student_reports",
            "attendance.add_attendancerecord",
            "attendance.change_attendancerecord",
            "attendance.view_attendancerecord",
            "attendance.add_attendancesegment",
            "attendance.change_attendancesegment",
            "attendance.view_attendancesegment",
            "attendance.add_attendancetopic",
            "attendance.change_attendancetopic",
            "attendance.view_attendancetopic",
            "progress.view_enrollmenttopicprogress",
        }
    },
    "Trainer": {
        "permissions": {
            "students.view_student",
            "students.view_studentcategory",
            "academics.view_course",
            "academics.view_coursemodule",
            "academics.view_coursetopic",
            "enrollments.view_enrollment",
            "enrollments.view_studentschedule",
            "enrollments.view_scheduleexception",
            "reports.view_student_reports",
            "reports.view_attendance_reports",
            "reports.view_progress_reports",
            "attendance.add_attendancerecord",
            "attendance.change_attendancerecord",
            "attendance.view_attendancerecord",
            "attendance.add_attendancesegment",
            "attendance.change_attendancesegment",
            "attendance.view_attendancesegment",
            "attendance.add_attendancetopic",
            "attendance.change_attendancetopic",
            "attendance.view_attendancetopic",
            "progress.add_enrollmenttopicprogress",
            "progress.change_enrollmenttopicprogress",
            "progress.view_enrollmenttopicprogress",
        }
    },
    "Accountant": {
        "permissions": {
            "students.view_student",
            "students.view_studentcategory",
            "academics.view_course",
            "academics.view_coursemodule",
            "academics.view_coursetopic",
            "enrollments.view_enrollment",
            "reports.view_student_reports",
            "reports.view_fee_reports",
            "fees.view_feeaccount",
            "fees.view_feeinstallment",
            "fees.add_feeinstallment",
            "fees.change_feeinstallment",
            "fees.add_payment",
            "fees.view_payment",
            "fees.void_payment",
            "fees.view_fee_reports",
        }
    },
}


class Command(BaseCommand):
    help = "Seed student categories and role groups, and optionally create the initial branch."

    def add_arguments(self, parser):
        parser.add_argument("--branch-code", help="Code for the initial branch, for example MAIN")
        parser.add_argument("--branch-name", help="Display name for the initial branch")

    @transaction.atomic
    def handle(self, *args, **options):
        branch_code = options.get("branch_code")
        branch_name = options.get("branch_name")
        if bool(branch_code) != bool(branch_name):
            raise CommandError("Provide both --branch-code and --branch-name, or neither.")

        category_count = 0
        for name in CATEGORY_NAMES:
            _, created = StudentCategory.objects.get_or_create(name=name)
            category_count += int(created)

        group_count = 0
        for group_name, rule in GROUP_RULES.items():
            group, created = Group.objects.get_or_create(name=group_name)
            group_count += int(created)
            permissions = self._permissions_for_rule(rule)
            # Keep the built-in roles deterministic.  Additive updates retain
            # permissions removed from the matrix and can silently preserve a
            # stale privilege after an upgrade or configuration correction.
            group.permissions.set(permissions)

        branch_message = "No branch requested."
        if branch_code and branch_name:
            branch, created = Branch.objects.get_or_create(
                branch_code=branch_code.strip().upper(),
                defaults={"branch_name": branch_name.strip()},
            )
            branch_message = f"{'Created' if created else 'Found'} branch {branch}."

        self.stdout.write(
            self.style.SUCCESS(
                f"Setup complete: {category_count} categories and {group_count} groups created. "
                f"{branch_message}"
            )
        )

    def _permissions_for_rule(self, rule):
        if "permissions" in rule:
            queries = []
            for permission_name in rule["permissions"]:
                app_label, codename = permission_name.split(".", 1)
                queries.append((app_label, codename))
            permissions = []
            for app_label, codename in queries:
                permission = Permission.objects.filter(
                    content_type__app_label=app_label,
                    codename=codename,
                ).first()
                if permission:
                    permissions.append(permission)
            return permissions

        apps = rule["apps"]
        actions = rule["actions"]
        excluded = rule.get("exclude_permissions", set())
        permissions = Permission.objects.filter(content_type__app_label__in=apps)
        return [
            permission
            for permission in permissions
            if permission.codename.split("_", 1)[0] in actions
            and f"{permission.content_type.app_label}.{permission.codename}"
            not in excluded
        ]
