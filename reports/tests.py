import csv
from datetime import datetime, time, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import Course
from attendance.models import AttendanceRecord, AttendanceSegment
from core.models import Branch
from enrollments.models import Enrollment, StudentSchedule
from fees.models import FeeAccount, FeeInstallment, Payment
from staff.models import Staff
from students.models import Student, StudentCategory


def grant(user, app_label, codename):
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label=app_label,
            codename=codename,
        )
    )


def local_datetime(on_date, hour, minute=0):
    return timezone.make_aware(
        datetime.combine(on_date, time(hour, minute)),
        timezone.get_current_timezone(),
    )


class ReportPermissionTests(TestCase):
    def test_anonymous_report_request_redirects_to_login(self):
        response = self.client.get(reverse("reports:students"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('reports:students')}",
        )

    def test_report_index_and_detail_require_report_permissions(self):
        user = User.objects.create_user(username="plain-user", password="safe-pass-123")
        self.client.force_login(user)

        self.assertEqual(self.client.get(reverse("reports:index")).status_code, 403)
        self.assertEqual(self.client.get(reverse("reports:students")).status_code, 403)

        grant(user, "reports", "view_student_reports")
        self.client.logout()
        self.client.force_login(user)

        self.assertEqual(self.client.get(reverse("reports:index")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:students")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:attendance")).status_code, 403)


class BranchScopedReportTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.month_start = self.today.replace(day=1)
        self.previous_month_date = self.month_start - timedelta(days=1)
        self.main = Branch.objects.create(
            branch_code="MAIN",
            branch_name="Main Centre",
        )
        self.north = Branch.objects.create(
            branch_code="NORTH",
            branch_name="North Centre",
        )
        self.category = StudentCategory.objects.create(name="College Student")
        self.course = Course.objects.create(
            course_code="PY",
            name="Python Programming",
            default_fee=Decimal("500.00"),
        )
        self.user = User.objects.create_user(
            username="branch-reporter",
            password="safe-pass-123",
        )
        self.user.groups.add(Group.objects.create(name="Trainer"))
        self.staff = Staff.objects.create(
            staff_code="TRN-1",
            user=self.user,
            first_name="Main",
            last_name="Trainer",
            phone="9876543200",
            designation="Trainer",
            joining_date=self.today,
            branch=self.main,
        )
        self.main_student = Student.objects.create(
            first_name="=Ledger",
            last_name="Student",
            phone="9876543201",
            category=self.category,
            branch=self.main,
        )
        self.north_student = Student.objects.create(
            first_name="North",
            last_name="Student",
            phone="9876543202",
            category=self.category,
            branch=self.north,
        )
        self.main_enrollment = Enrollment.objects.create(
            student=self.main_student,
            course=self.course,
            branch=self.main,
            join_date=self.today,
            primary_trainer=self.staff,
            agreed_fee=Decimal("500.00"),
        )
        self.north_enrollment = Enrollment.objects.create(
            student=self.north_student,
            course=self.course,
            branch=self.north,
            join_date=self.today,
            agreed_fee=Decimal("900.00"),
        )

    def login_with(self, *permissions):
        for app_label, codename in permissions:
            grant(self.user, app_label, codename)
        self.client.force_login(self.user)

    @staticmethod
    def csv_rows(response):
        content = response.content.decode("utf-8-sig")
        return list(csv.reader(StringIO(content)))

    def test_student_and_enrollment_reports_are_scoped_and_csv_safe(self):
        self.login_with(("reports", "view_student_reports"))

        response = self.client.get(reverse("reports:students"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["students"]), [self.main_student])
        self.assertEqual(list(response.context["enrollments"]), [self.main_enrollment])
        self.assertNotIn("fee_status", response.context["form"].fields)
        self.assertEqual(
            list(response.context["form"].fields["branch"].queryset),
            [self.main],
        )

        student_export = self.client.get(
            reverse("reports:students"),
            {"export": "students"},
        )
        student_rows = self.csv_rows(student_export)
        self.assertEqual(student_rows[1][2], "'=Ledger Student")
        self.assertEqual(student_rows[1][0], self.main_student.student_code)
        self.assertNotContains(student_export, self.north_student.student_code)

        enrollment_export = self.client.get(
            reverse("reports:students"),
            {"export": "enrollments"},
        )
        enrollment_rows = self.csv_rows(enrollment_export)
        self.assertEqual(enrollment_rows[1][0], self.main_enrollment.enrollment_code)
        self.assertNotContains(enrollment_export, self.north_enrollment.enrollment_code)

        # Unknown form keys cannot re-enable the fee filter, and a branch outside
        # the user's allowed choices produces no report result.
        response = self.client.get(
            reverse("reports:students"),
            {"fee_status": "PAID", "branch": self.north.pk},
        )
        self.assertFalse(response.context["form"].is_valid())
        self.assertEqual(list(response.context["students"]), [])

    def test_historical_branch_and_trainer_remain_filterable(self):
        self.main.is_active = False
        self.main.save(update_fields=("is_active", "updated_at"))
        self.staff.status = Staff.Status.INACTIVE
        self.staff.save(update_fields=("status", "updated_at"))
        self.login_with(("reports", "view_student_reports"))

        response = self.client.get(reverse("reports:students"))
        form = response.context["form"]

        self.assertIn(self.main, form.fields["branch"].queryset)
        self.assertIn(self.staff, form.fields["trainer"].queryset)

    def test_attendance_month_default_survives_csv_and_ignores_cancelled_hours(self):
        self.login_with(("reports", "view_attendance_reports"))
        current = AttendanceRecord.objects.create(
            enrollment=self.main_enrollment,
            date=self.today,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.user,
        )
        AttendanceSegment.objects.create(
            attendance_record=current,
            check_in=local_datetime(self.today, 9),
            check_out=local_datetime(self.today, 11),
        )
        old = AttendanceRecord.objects.create(
            enrollment=self.main_enrollment,
            date=self.previous_month_date,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.user,
        )
        AttendanceSegment.objects.create(
            attendance_record=old,
            check_in=local_datetime(self.previous_month_date, 9),
            check_out=local_datetime(self.previous_month_date, 12),
        )
        cancelled_enrollment = Enrollment.objects.create(
            student=self.main_student,
            course=self.course,
            branch=self.main,
            join_date=self.previous_month_date,
            agreed_fee=Decimal("100.00"),
        )
        cancelled = AttendanceRecord.objects.create(
            enrollment=cancelled_enrollment,
            date=self.today,
            status=AttendanceRecord.Status.CANCELLED,
            created_by=self.user,
        )
        # The database can contain imported/corrected legacy rows that predate
        # model validation. Reporting must still exclude their cancelled time.
        AttendanceSegment.objects.create(
            attendance_record=cancelled,
            check_in=local_datetime(self.today, 12),
            check_out=local_datetime(self.today, 13),
        )
        north_record = AttendanceRecord.objects.create(
            enrollment=self.north_enrollment,
            date=self.today,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.user,
        )
        AttendanceSegment.objects.create(
            attendance_record=north_record,
            check_in=local_datetime(self.today, 9),
            check_out=local_datetime(self.today, 18),
        )

        response = self.client.get(reverse("reports:attendance"))

        self.assertEqual(response.context["form"]["date_from"].value(), self.month_start.isoformat())
        self.assertEqual(response.context["form"]["date_to"].value(), self.today.isoformat())
        self.assertEqual({item.pk for item in response.context["records"]}, {current.pk, cancelled.pk})
        self.assertEqual(response.context["total_hours"], Decimal("2.00"))

        export = self.client.get(reverse("reports:attendance"), {"export": "csv"})
        rows = self.csv_rows(export)
        self.assertEqual(len(rows), 3)
        self.assertNotIn(self.previous_month_date.strftime("%d-%m-%Y"), export.content.decode("utf-8-sig"))
        hours_by_status = {row[5]: row[7] for row in rows[1:]}
        self.assertEqual(hours_by_status["Present"], "2.00")
        self.assertEqual(hours_by_status["Cancelled"], "0.00")

    def test_fee_month_default_active_totals_and_export_are_scoped(self):
        self.login_with(("reports", "view_fee_reports"))
        main_account = FeeAccount.objects.create(
            enrollment=self.main_enrollment,
            agreed_fee=Decimal("500.00"),
            discount_amount=Decimal("0.00"),
        )
        north_account = FeeAccount.objects.create(
            enrollment=self.north_enrollment,
            agreed_fee=Decimal("900.00"),
            discount_amount=Decimal("0.00"),
        )
        current = Payment.objects.create(
            fee_account=main_account,
            receipt_number="RCP-CURRENT",
            payment_date=self.today,
            amount=Decimal("100.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
        )
        old = Payment.objects.create(
            fee_account=main_account,
            receipt_number="RCP-OLD",
            payment_date=self.previous_month_date,
            amount=Decimal("75.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
        )
        void = Payment.objects.create(
            fee_account=main_account,
            receipt_number="RCP-VOID",
            payment_date=self.today,
            amount=Decimal("40.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
            status=Payment.Status.VOID,
            void_reason="Duplicate",
            voided_by=self.user,
            voided_at=timezone.now(),
        )
        north_payment = Payment.objects.create(
            fee_account=north_account,
            receipt_number="RCP-NORTH",
            payment_date=self.today,
            amount=Decimal("800.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
        )

        response = self.client.get(reverse("reports:fees"))

        self.assertEqual(response.context["form"]["payment_from"].value(), self.month_start.isoformat())
        self.assertEqual(response.context["form"]["payment_to"].value(), self.today.isoformat())
        self.assertEqual({item.pk for item in response.context["payments"]}, {current.pk, void.pk})
        self.assertEqual([item.pk for item in response.context["accounts"]], [main_account.pk])
        self.assertEqual(response.context["collected"], Decimal("100.00"))
        # Balance is lifetime account state, while the collection card and
        # payment rows honor the selected month-to-date period.
        self.assertEqual(response.context["total_balance"], Decimal("325.00"))

        export = self.client.get(reverse("reports:fees"), {"export": "payments"})
        export_text = export.content.decode("utf-8-sig")
        self.assertIn(current.receipt_number, export_text)
        self.assertIn(void.receipt_number, export_text)
        self.assertNotIn(old.receipt_number, export_text)
        self.assertNotIn(north_payment.receipt_number, export_text)

        receipt_search = self.client.get(
            reverse("reports:fees"),
            {"q": current.receipt_number},
        )
        self.assertEqual(
            [item.pk for item in receipt_search.context["accounts"]],
            [main_account.pk],
        )
        self.assertEqual(
            [item.pk for item in receipt_search.context["payments"]],
            [current.pk],
        )

    def test_due_today_filter_does_not_include_an_overdue_account(self):
        self.login_with(("reports", "view_fee_reports"))
        due_account = FeeAccount.objects.create(
            enrollment=self.main_enrollment,
            agreed_fee=Decimal("500.00"),
            discount_amount=Decimal("0.00"),
        )
        FeeInstallment.objects.create(
            fee_account=due_account,
            installment_number=1,
            due_date=self.today,
            amount=Decimal("500.00"),
        )
        overdue_enrollment = Enrollment.objects.create(
            student=self.main_student,
            course=self.course,
            branch=self.main,
            join_date=self.previous_month_date,
            agreed_fee=Decimal("500.00"),
        )
        overdue_account = FeeAccount.objects.create(
            enrollment=overdue_enrollment,
            agreed_fee=Decimal("500.00"),
            discount_amount=Decimal("0.00"),
        )
        FeeInstallment.objects.create(
            fee_account=overdue_account,
            installment_number=1,
            due_date=self.today - timedelta(days=1),
            amount=Decimal("250.00"),
        )
        FeeInstallment.objects.create(
            fee_account=overdue_account,
            installment_number=2,
            due_date=self.today,
            amount=Decimal("250.00"),
        )

        response = self.client.get(
            reverse("reports:fees"),
            {"account_state": "DUE_TODAY"},
        )

        self.assertEqual([item.pk for item in response.context["accounts"]], [due_account.pk])

    def test_progress_completion_date_filter_and_zero_topic_course(self):
        self.login_with(("reports", "view_progress_reports"))
        completed = Enrollment.objects.create(
            student=self.main_student,
            course=self.course,
            branch=self.main,
            join_date=self.previous_month_date,
            completion_date=self.today,
            status=Enrollment.Status.COMPLETED,
            agreed_fee=Decimal("500.00"),
        )

        response = self.client.get(
            reverse("reports:progress"),
            {
                "completion_from": self.today.isoformat(),
                "completion_to": self.today.isoformat(),
            },
        )

        self.assertEqual([row.enrollment.pk for row in response.context["rows"]], [completed.pk])
        self.assertIsNone(response.context["rows"][0].summary.academic_percentage)
        self.assertContains(response, "Not configured")


class ReportPaginationTests(TestCase):
    page_size = 25

    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.localdate()
        cls.branch = Branch.objects.create(
            branch_code="PAGE",
            branch_name="Pagination Centre",
        )
        cls.category = StudentCategory.objects.create(name="Pagination Students")
        cls.course = Course.objects.create(
            course_code="PAG",
            name="Pagination Course",
            default_fee=Decimal("100.00"),
            planned_training_hours=Decimal("20.00"),
        )
        cls.user = User.objects.create_superuser(
            username="pagination-reporter",
            email="",
            password="safe-pass-123",
        )
        cls.students = []
        cls.enrollments = []
        cls.accounts = []
        cls.payments = []
        for index in range(cls.page_size + 1):
            student = Student.objects.create(
                student_code=f"IMM-PAGE-{index:03d}",
                first_name=f"Pagination {index:03d}",
                last_name="Student",
                phone=f"9000000{index:03d}",
                category=cls.category,
                branch=cls.branch,
            )
            enrollment = Enrollment.objects.create(
                enrollment_code=f"ENR-PAGE-{index:03d}",
                student=student,
                course=cls.course,
                branch=cls.branch,
                join_date=cls.today,
                agreed_fee=Decimal("100.00"),
            )
            attendance = AttendanceRecord.objects.create(
                enrollment=enrollment,
                date=cls.today,
                status=AttendanceRecord.Status.PRESENT,
                created_by=cls.user,
            )
            AttendanceSegment.objects.create(
                attendance_record=attendance,
                check_in=local_datetime(cls.today, 9),
                check_out=local_datetime(cls.today, 10),
            )
            account = FeeAccount.objects.create(
                enrollment=enrollment,
                agreed_fee=Decimal("100.00"),
                discount_amount=Decimal("0.00"),
            )
            payment = Payment.objects.create(
                fee_account=account,
                receipt_number=f"RCP-PAGE-{index:03d}",
                payment_date=cls.today,
                amount=Decimal("10.00"),
                payment_mode=Payment.Mode.CASH,
                received_by=cls.user,
            )
            cls.students.append(student)
            cls.enrollments.append(enrollment)
            cls.accounts.append(account)
            cls.payments.append(payment)

    def setUp(self):
        self.client.force_login(self.user)

    @staticmethod
    def csv_rows(response):
        return list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))

    def test_student_tables_paginate_independently_and_exports_stay_complete(self):
        response = self.client.get(
            reverse("reports:students"),
            {"students_page": 2, "enrollments_page": 1},
        )

        self.assertEqual(response.context["students_page"].paginator.count, 26)
        self.assertEqual(response.context["enrollments_page"].paginator.count, 26)
        self.assertEqual(len(response.context["students"]), 1)
        self.assertEqual(len(response.context["enrollments"]), 25)
        self.assertContains(response, "enrollments_page=2")

        students_export = self.client.get(
            reverse("reports:students"),
            {"students_page": 2, "export": "students"},
        )
        enrollments_export = self.client.get(
            reverse("reports:students"),
            {"enrollments_page": 2, "export": "enrollments"},
        )
        self.assertEqual(len(self.csv_rows(students_export)), 27)
        self.assertEqual(len(self.csv_rows(enrollments_export)), 27)

    def test_attendance_detail_and_summary_paginate_with_full_total_and_export(self):
        response = self.client.get(
            reverse("reports:attendance"),
            {"attendance_page": 2, "summary_page": 2},
        )

        self.assertEqual(response.context["records_page"].paginator.count, 26)
        self.assertEqual(response.context["summary_page"].paginator.count, 26)
        self.assertEqual(len(response.context["records"]), 1)
        self.assertEqual(len(response.context["summary_rows"]), 1)
        self.assertEqual(response.context["total_hours"], Decimal("26.00"))

        export = self.client.get(
            reverse("reports:attendance"),
            {"attendance_page": 2, "export": "csv"},
        )
        self.assertEqual(len(self.csv_rows(export)), 27)

    def test_progress_is_summarized_after_pagination_and_export_remains_full(self):
        from reports import views as report_views

        with patch(
            "reports.views.progress_summaries",
            wraps=report_views.progress_summaries,
        ) as summaries:
            response = self.client.get(
                reverse("reports:progress"),
                {"progress_page": 2},
            )

        self.assertEqual(response.context["rows_page"].paginator.count, 26)
        self.assertEqual(len(response.context["rows"]), 1)
        self.assertEqual(len(summaries.call_args.args[0]), 1)

        export = self.client.get(
            reverse("reports:progress"),
            {"progress_page": 2, "export": "csv"},
        )
        self.assertEqual(len(self.csv_rows(export)), 27)

    def test_fee_tables_paginate_independently_without_changing_totals_or_exports(self):
        response = self.client.get(
            reverse("reports:fees"),
            {"accounts_page": 2, "payments_page": 2},
        )

        self.assertEqual(response.context["accounts_page"].paginator.count, 26)
        self.assertEqual(response.context["payments_page"].paginator.count, 26)
        self.assertEqual(len(response.context["accounts"]), 1)
        self.assertEqual(len(response.context["payments"]), 1)
        self.assertEqual(response.context["collected"], Decimal("260.00"))
        self.assertEqual(response.context["total_balance"], Decimal("2340.00"))

        accounts_export = self.client.get(
            reverse("reports:fees"),
            {"accounts_page": 2, "export": "accounts"},
        )
        payments_export = self.client.get(
            reverse("reports:fees"),
            {"payments_page": 2, "export": "payments"},
        )
        self.assertEqual(len(self.csv_rows(accounts_export)), 27)
        self.assertEqual(len(self.csv_rows(payments_export)), 27)


class DashboardOperationalMetricTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.main = Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        self.north = Branch.objects.create(branch_code="NORTH", branch_name="North Centre")
        self.category = StudentCategory.objects.create(name="Job Seeker")
        self.course = Course.objects.create(course_code="WEB", name="Web Development")
        self.user = User.objects.create_user(username="dashboard-trainer", password="safe-pass-123")
        self.user.groups.add(Group.objects.create(name="Trainer"))
        Staff.objects.create(
            staff_code="TRN-DASH",
            user=self.user,
            first_name="Dashboard",
            last_name="Trainer",
            phone="9876543299",
            designation="Trainer",
            joining_date=self.today,
            branch=self.main,
        )

    def enrollment(self, label, *, branch=None):
        branch = branch or self.main
        student = Student.objects.create(
            first_name=label,
            phone=f"98765{Student.objects.count():05d}",
            category=self.category,
            branch=branch,
        )
        enrollment = Enrollment.objects.create(
            student=student,
            course=self.course,
            branch=branch,
            join_date=self.today,
        )
        StudentSchedule.objects.create(
            enrollment=enrollment,
            day_of_week=self.today.weekday(),
            start_time=time(9),
            end_time=time(10),
            effective_from=self.today,
        )
        return enrollment

    def test_not_arrived_requires_checkin_excludes_leave_and_counts_closed_segments(self):
        grant(self.user, "enrollments", "view_enrollment")
        grant(self.user, "attendance", "view_attendancerecord")
        completed = self.enrollment("Completed")
        excused = self.enrollment("Excused")
        missing = self.enrollment("Missing")
        phantom = self.enrollment("No Segment")
        active = self.enrollment("Checked In")

        completed_record = AttendanceRecord.objects.create(
            enrollment=completed,
            date=self.today,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.user,
        )
        AttendanceSegment.objects.create(
            attendance_record=completed_record,
            check_in=local_datetime(self.today, 8),
            check_out=local_datetime(self.today, 9),
        )
        AttendanceSegment.objects.create(
            attendance_record=completed_record,
            check_in=local_datetime(self.today, 10),
            check_out=local_datetime(self.today, 11),
        )
        AttendanceRecord.objects.create(
            enrollment=excused,
            date=self.today,
            status=AttendanceRecord.Status.LEAVE,
            created_by=self.user,
        )
        AttendanceRecord.objects.create(
            enrollment=phantom,
            date=self.today,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.user,
        )
        active_record = AttendanceRecord.objects.create(
            enrollment=active,
            date=self.today,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.user,
        )
        AttendanceSegment.objects.create(
            attendance_record=active_record,
            check_in=local_datetime(self.today, 12),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.context["expected_students"], 5)
        self.assertEqual(response.context["checked_in_count"], 1)
        self.assertEqual(response.context["completed_today"], 2)
        self.assertEqual(response.context["not_arrived_count"], 2)

    def test_fee_dashboard_totals_are_branch_scoped(self):
        grant(self.user, "fees", "view_feeaccount")
        main_enrollment = self.enrollment("Main Fee")
        north_enrollment = self.enrollment("North Fee", branch=self.north)
        main_account = FeeAccount.objects.create(
            enrollment=main_enrollment,
            agreed_fee=Decimal("300.00"),
        )
        north_account = FeeAccount.objects.create(
            enrollment=north_enrollment,
            agreed_fee=Decimal("900.00"),
        )
        Payment.objects.create(
            fee_account=main_account,
            receipt_number="RCP-DASH-MAIN",
            payment_date=self.today,
            amount=Decimal("50.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
        )
        Payment.objects.create(
            fee_account=north_account,
            receipt_number="RCP-DASH-NORTH",
            payment_date=self.today,
            amount=Decimal("800.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.context["today_collection"], Decimal("50.00"))
        self.assertEqual(response.context["total_outstanding"], Decimal("250.00"))
