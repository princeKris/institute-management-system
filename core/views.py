from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.views.generic import TemplateView

from .models import Branch


class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = "core/dashboard.html"

    def get_context_data(self, **kwargs):
        from academics.models import Course
        from enrollments.access import branches_for_user, get_enrollment_access_scope
        from enrollments.models import Enrollment
        from enrollments.services import expected_sessions_for_date
        from fees.access import scope_fee_account_queryset, scope_payment_queryset
        from fees.models import FeeAccount, MONEY_FIELD, MONEY_ZERO, Payment
        from staff.access import get_staff_branch_scope
        from staff.models import Staff
        from students.models import Student, StudentCategory

        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        branch_scope = get_staff_branch_scope(self.request.user)
        enrollment_scope = get_enrollment_access_scope(self.request.user)
        branch_choices = branches_for_user(self.request.user).filter(
            is_active=True
        ).order_by("branch_name")
        selected_branch = None
        requested_branch = self.request.GET.get("branch", "").strip()
        if requested_branch.isdigit():
            selected_branch = branch_choices.filter(pk=int(requested_branch)).first()
        if selected_branch is None and not enrollment_scope.is_global:
            selected_branch = branch_choices.filter(pk=enrollment_scope.branch_id).first()

        period = self.request.GET.get("period", "30")
        if period not in {"7", "30", "90"}:
            period = "30"
        period_start = today - timedelta(days=int(period) - 1)

        students = Student.objects.filter(status=Student.Status.ACTIVE)
        staff_members = Staff.objects.filter(status=Staff.Status.ACTIVE)
        if branch_scope.restricted:
            if branch_scope.branch_id is None:
                students = students.none()
                staff_members = staff_members.none()
            else:
                students = students.filter(branch_id=branch_scope.branch_id)
                staff_members = staff_members.filter(branch_id=branch_scope.branch_id)
        if selected_branch:
            students = students.filter(branch=selected_branch)
            staff_members = staff_members.filter(branch=selected_branch)
        context.update(
            {
                "active_students": students.count(),
                "active_staff": staff_members.count(),
                "active_courses": Course.objects.filter(is_active=True).count(),
                "active_categories": StudentCategory.objects.filter(is_active=True).count(),
                "current_branch": (
                    selected_branch
                    or (
                        Branch.objects.filter(pk=branch_scope.branch_id).first()
                        if branch_scope.restricted and branch_scope.branch_id
                        else None
                    )
                ),
                "branches": branch_choices,
                "selected_branch": selected_branch,
                "selected_period": period,
                "period_start": period_start,
                "today": today,
            }
        )

        can_view_enrollments = self.request.user.has_perm(
            "enrollments.view_enrollment"
        )
        if can_view_enrollments:
            enrollment_queryset = Enrollment.objects.select_related(
                "student", "course", "branch", "primary_trainer"
            ).filter(join_date__lte=today)
            if not enrollment_scope.is_global:
                if enrollment_scope.branch_id is None:
                    enrollment_queryset = enrollment_queryset.none()
                else:
                    enrollment_queryset = enrollment_queryset.filter(
                        branch_id=enrollment_scope.branch_id
                    )
            if selected_branch:
                enrollment_queryset = enrollment_queryset.filter(
                    branch=selected_branch
                )
            new_enrollments = enrollment_queryset.filter(
                join_date__gte=period_start
            ).order_by("-join_date", "-id")
            nearing_completion = enrollment_queryset.filter(
                status=Enrollment.Status.ACTIVE,
                expected_completion_date__gte=today,
                expected_completion_date__lte=today + timedelta(days=30),
            ).order_by("expected_completion_date", "enrollment_code")
            expected = expected_sessions_for_date(
                today,
                user=self.request.user,
                branch=selected_branch,
            )
            expected_enrollment_ids = {item.enrollment.pk for item in expected}
            context.update(
                {
                    "expected_sessions": expected,
                    "expected_students": len(expected_enrollment_ids),
                    "new_enrollments": new_enrollments[:8],
                    "new_enrollment_count": new_enrollments.count(),
                    "nearing_completion": nearing_completion[:8],
                    "nearing_completion_count": nearing_completion.count(),
                }
            )
        else:
            expected_enrollment_ids = set()

        if self.request.user.has_perm("attendance.view_attendancerecord"):
            from attendance.access import scope_attendance_queryset
            from attendance.models import AttendanceRecord, AttendanceSegment

            today_records = scope_attendance_queryset(
                AttendanceRecord.objects.select_related(
                    "enrollment__student", "enrollment__course"
                ).filter(date=today),
                self.request.user,
            )
            if selected_branch:
                today_records = today_records.filter(
                    enrollment__branch=selected_branch
                )
            scoped_segments = AttendanceSegment.objects.filter(
                attendance_record__in=today_records,
            )
            valid_statuses = (
                AttendanceRecord.Status.PRESENT,
                AttendanceRecord.Status.LATE,
            )
            open_segments = scoped_segments.filter(
                attendance_record__status__in=valid_statuses,
                check_out__isnull=True,
            ).select_related(
                "attendance_record__enrollment__student",
                "attendance_record__enrollment__course",
                "trainer",
            )
            completed_segments = scoped_segments.filter(
                attendance_record__status__in=valid_statuses,
                check_out__isnull=False,
            )
            arrived_ids = set(
                scoped_segments.filter(
                    attendance_record__status__in=valid_statuses,
                ).values_list(
                    "attendance_record__enrollment_id",
                    flat=True,
                )
            )
            excused_ids = set(
                today_records.filter(
                    status__in=(
                        AttendanceRecord.Status.LEAVE,
                        AttendanceRecord.Status.CANCELLED,
                        AttendanceRecord.Status.HOLIDAY,
                    )
                ).values_list("enrollment_id", flat=True)
            )
            not_arrived_ids = expected_enrollment_ids - arrived_ids - excused_ids
            context.update(
                {
                    "checked_in_count": open_segments.values(
                        "attendance_record_id"
                    ).distinct().count(),
                    "checked_in_segments": open_segments.order_by("check_in")[:8],
                    # One AttendanceRecord can contain several valid daily
                    # sessions; completed operations therefore count closed
                    # segments rather than collapsing them to a student-day.
                    "completed_today": completed_segments.count(),
                    "not_arrived_count": len(not_arrived_ids),
                }
            )

        can_view_fees = self.request.user.has_perm(
            "fees.view_feeaccount"
        ) or self.request.user.has_perm("reports.view_fee_reports")
        if can_view_fees:
            accounts = scope_fee_account_queryset(
                FeeAccount.objects.with_totals(),
                user=self.request.user,
                branch=selected_branch,
            )
            payments = scope_payment_queryset(
                Payment.objects.filter(
                    status=Payment.Status.ACTIVE,
                    payment_date=today,
                ),
                user=self.request.user,
                branch=selected_branch,
            )
            context.update(
                {
                    "today_collection": payments.aggregate(
                        total=Coalesce(
                            Sum("amount"),
                            MONEY_ZERO,
                            output_field=MONEY_FIELD,
                        )
                    )["total"],
                    "total_outstanding": sum(
                        (account.balance for account in accounts),
                        Decimal("0.00"),
                    ),
                }
            )
        return context
