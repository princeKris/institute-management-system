import csv
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.mixins import (
    LoginRequiredMixin,
    PermissionRequiredMixin,
    UserPassesTestMixin,
)
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import (
    Count,
    DurationField,
    ExpressionWrapper,
    F,
    Prefetch,
    Q,
    Sum,
)
from django.http import HttpResponse
from django.utils import timezone
from django.views.generic import TemplateView

from attendance.access import scope_attendance_queryset
from attendance.models import AttendanceRecord
from enrollments.access import scope_enrollment_queryset
from enrollments.models import Enrollment
from fees.access import scope_fee_account_queryset, scope_payment_queryset
from fees.models import FeeAccount, Payment
from fees.services import DueState, decorate_fee_accounts, filter_fee_accounts_by_due_state
from progress.services import progress_summaries
from students.access import scope_student_queryset
from students.models import Student

from .forms import (
    AttendanceReportFilterForm,
    FeeReportFilterForm,
    ProgressReportFilterForm,
    StudentReportFilterForm,
)


REPORT_PAGE_SIZE = 25


def _csv_response(filename, headers, rows):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(headers)
    writer.writerows(tuple(_csv_safe_cell(value) for value in row) for row in rows)
    return response


def _csv_safe_cell(value):
    """Keep user-entered text from being interpreted as an Excel formula."""
    if not isinstance(value, str):
        return value
    candidate = value.lstrip(" \t\r\n")
    if candidate.startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


def _period_data(querydict, start_name, end_name):
    """Apply month-to-date defaults without overriding deliberately blank fields.

    Export links add only an ``export`` parameter on an unfiltered report.  Using
    membership checks instead of truthiness makes the HTML and CSV result sets
    identical, while still letting a user submit blank dates for all-time data.
    """
    data = querydict.copy()
    today = timezone.localdate()
    if start_name not in data:
        data[start_name] = today.replace(day=1).isoformat()
    if end_name not in data:
        data[end_name] = today.isoformat()
    return data


def _search_enrollment(queryset, term):
    for word in term.split():
        queryset = queryset.filter(
            Q(enrollment_code__icontains=word)
            | Q(student__student_code__icontains=word)
            | Q(student__reference_number__icontains=word)
            | Q(student__first_name__icontains=word)
            | Q(student__last_name__icontains=word)
            | Q(student__phone__icontains=word)
        )
    return queryset


def _search_student(queryset, term):
    for word in term.split():
        queryset = queryset.filter(
            Q(student_code__icontains=word)
            | Q(reference_number__icontains=word)
            | Q(first_name__icontains=word)
            | Q(last_name__icontains=word)
            | Q(phone__icontains=word)
        )
    return queryset


def _attendance_duration(record):
    if record.status not in (
        AttendanceRecord.Status.PRESENT,
        AttendanceRecord.Status.LATE,
    ):
        return timedelta()
    return record.total_duration


def _page(request, items, parameter):
    return Paginator(items, REPORT_PAGE_SIZE).get_page(request.GET.get(parameter))


def _pagination_query(request, parameter):
    """Keep filters and the other tables' pages in independent page links."""
    query = request.GET.copy()
    query.pop(parameter, None)
    query.pop("export", None)
    return query.urlencode()


def _decimal_hours(duration):
    seconds = duration.total_seconds() if duration else 0
    return Decimal(str(seconds / 3600)).quantize(Decimal("0.01"))


class AuthenticatedReportMixin(LoginRequiredMixin):
    """Redirect anonymous users, but return a real 403 to signed-in users."""

    raise_exception = True

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            raise PermissionDenied
        return redirect_to_login(
            self.request.get_full_path(),
            self.get_login_url(),
            self.get_redirect_field_name(),
        )


class ReportPermissionMixin(AuthenticatedReportMixin, PermissionRequiredMixin):
    raise_exception = True


class ReportIndexView(AuthenticatedReportMixin, UserPassesTestMixin, TemplateView):
    template_name = "reports/index.html"
    raise_exception = True

    report_permissions = (
        "reports.view_student_reports",
        "reports.view_attendance_reports",
        "reports.view_progress_reports",
        "reports.view_fee_reports",
    )

    def test_func(self):
        return any(self.request.user.has_perm(item) for item in self.report_permissions)


class StudentReportView(ReportPermissionMixin, TemplateView):
    permission_required = "reports.view_student_reports"
    template_name = "reports/student_report.html"

    def _result(self):
        form = StudentReportFilterForm(self.request.GET, user=self.request.user)
        students = scope_student_queryset(
            Student.objects.select_related("category", "branch"),
            self.request.user,
        )
        enrollments = scope_enrollment_queryset(
            Enrollment.objects.select_related(
                "student", "student__category", "course", "primary_trainer", "branch"
            ),
            user=self.request.user,
        )
        if not form.is_valid():
            return form, students.none(), enrollments.none()
        data = form.cleaned_data
        term = data.get("q", "").strip()
        if term:
            students = _search_student(students, term)
            enrollments = _search_enrollment(enrollments, term)
        if data.get("status"):
            students = students.filter(status=data["status"])
            enrollments = enrollments.filter(student__status=data["status"])
        if data.get("category"):
            students = students.filter(category=data["category"])
            enrollments = enrollments.filter(student__category=data["category"])
        if data.get("branch"):
            students = students.filter(branch=data["branch"])
            enrollments = enrollments.filter(branch=data["branch"])

        enrollment_filter_requested = False
        if data.get("course"):
            enrollments = enrollments.filter(course=data["course"])
            enrollment_filter_requested = True
        if data.get("trainer"):
            enrollments = enrollments.filter(primary_trainer=data["trainer"])
            enrollment_filter_requested = True
        if data.get("enrollment_status"):
            enrollments = enrollments.filter(status=data["enrollment_status"])
            enrollment_filter_requested = True
        if data.get("schedule_day") not in (None, ""):
            enrollments = enrollments.filter(
                schedules__day_of_week=data["schedule_day"],
                schedules__is_active=True,
            )
            enrollment_filter_requested = True
        if data.get("admission_from"):
            enrollments = enrollments.filter(join_date__gte=data["admission_from"])
            enrollment_filter_requested = True
        if data.get("admission_to"):
            enrollments = enrollments.filter(join_date__lte=data["admission_to"])
            enrollment_filter_requested = True
        fee_status = data.get("fee_status")
        if fee_status:
            account_ids = scope_fee_account_queryset(
                FeeAccount.objects.all(),
                user=self.request.user,
            )
            account_ids = {
                "PAID": account_ids.paid,
                "PARTIAL": account_ids.partially_paid,
                "UNPAID": account_ids.unpaid,
                "OUTSTANDING": account_ids.outstanding,
            }[fee_status]().values("enrollment_id")
            enrollments = enrollments.filter(id__in=account_ids)
            enrollment_filter_requested = True

        enrollments = enrollments.distinct().order_by(
            "-join_date", "student__first_name", "student__last_name", "id"
        )
        if enrollment_filter_requested:
            students = students.filter(enrollments__in=enrollments)
        students = students.distinct().order_by("student_code").prefetch_related(
            Prefetch(
                "enrollments",
                queryset=enrollments,
                to_attr="report_enrollments",
            )
        )
        return form, students, enrollments

    def get(self, request, *args, **kwargs):
        form, students, enrollments = self._result()
        export = request.GET.get("export")
        if export in ("csv", "students") and form.is_valid():
            return _csv_response(
                f"student-report-{timezone.localdate():%Y%m%d}.csv",
                (
                    "Student code",
                    "Reference",
                    "Name",
                    "Category",
                    "Phone",
                    "Email",
                    "Branch",
                    "Joining date",
                    "Status",
                ),
                (
                    (
                        item.student_code,
                        item.reference_number,
                        item.full_name,
                        item.category.name,
                        item.phone,
                        item.email,
                        item.branch.branch_name,
                        item.joining_date.strftime("%d-%m-%Y"),
                        item.get_status_display(),
                    )
                    for item in students
                ),
            )
        if export == "enrollments" and form.is_valid():
            return _csv_response(
                f"enrollment-report-{timezone.localdate():%Y%m%d}.csv",
                (
                    "Enrollment",
                    "Student code",
                    "Student",
                    "Category",
                    "Course code",
                    "Course",
                    "Trainer",
                    "Branch",
                    "Admission date",
                    "Expected completion",
                    "Completion date",
                    "Status",
                ),
                (
                    (
                        item.enrollment_code,
                        item.student.student_code,
                        item.student.full_name,
                        item.student.category.name,
                        item.course.course_code,
                        item.course.name,
                        item.primary_trainer.full_name
                        if item.primary_trainer
                        else "",
                        item.branch.branch_name,
                        item.join_date.strftime("%d-%m-%Y"),
                        item.expected_completion_date.strftime("%d-%m-%Y")
                        if item.expected_completion_date
                        else "",
                        item.completion_date.strftime("%d-%m-%Y")
                        if item.completion_date
                        else "",
                        item.get_status_display(),
                    )
                    for item in enrollments
                ),
            )
        students_page = _page(request, students, "students_page")
        enrollments_page = _page(request, enrollments, "enrollments_page")
        context = self.get_context_data(**kwargs)
        context.update(
            {
                "form": form,
                "students": students_page,
                "students_page": students_page,
                "students_query": _pagination_query(request, "students_page"),
                "enrollments": enrollments_page,
                "enrollments_page": enrollments_page,
                "enrollments_query": _pagination_query(
                    request, "enrollments_page"
                ),
            }
        )
        return self.render_to_response(context)


class AttendanceReportView(ReportPermissionMixin, TemplateView):
    permission_required = "reports.view_attendance_reports"
    template_name = "reports/attendance_report.html"

    def _result(self):
        data = _period_data(self.request.GET, "date_from", "date_to")
        form = AttendanceReportFilterForm(data, user=self.request.user)
        queryset = scope_attendance_queryset(
            AttendanceRecord.objects.select_related(
                "enrollment__student", "enrollment__course", "enrollment__branch"
            ).prefetch_related("segments"),
            self.request.user,
        )
        if not form.is_valid():
            return form, queryset.none()
        data = form.cleaned_data
        if data.get("date_from"):
            queryset = queryset.filter(date__gte=data["date_from"])
        if data.get("date_to"):
            queryset = queryset.filter(date__lte=data["date_to"])
        if data.get("branch"):
            queryset = queryset.filter(enrollment__branch=data["branch"])
        if data.get("course"):
            queryset = queryset.filter(enrollment__course=data["course"])
        if data.get("status"):
            queryset = queryset.filter(status=data["status"])
        term = data.get("q", "").strip()
        if term:
            enrollment_ids = _search_enrollment(
                scope_enrollment_queryset(
                    Enrollment.objects.all(),
                    user=self.request.user,
                ),
                term,
            ).values("pk")
            queryset = queryset.filter(enrollment_id__in=enrollment_ids)
        return form, queryset.order_by("-date", "enrollment__enrollment_code")

    def get(self, request, *args, **kwargs):
        form, records = self._result()
        if request.GET.get("export") == "csv" and form.is_valid():
            return _csv_response(
                f"attendance-report-{timezone.localdate():%Y%m%d}.csv",
                (
                    "Date",
                    "Enrollment",
                    "Student",
                    "Course",
                    "Branch",
                    "Status",
                    "Source",
                    "Hours",
                ),
                (
                    (
                        record.date.strftime("%d-%m-%Y"),
                        record.enrollment.enrollment_code,
                        record.enrollment.student.full_name,
                        record.enrollment.course.name,
                        record.enrollment.branch.branch_name,
                        record.get_status_display(),
                        record.get_source_display(),
                        f"{_attendance_duration(record).total_seconds() / 3600:.2f}",
                    )
                    for record in records
                ),
            )

        attended_statuses = (
            AttendanceRecord.Status.PRESENT,
            AttendanceRecord.Status.LATE,
        )
        duration = ExpressionWrapper(
            F("segments__check_out") - F("segments__check_in"),
            output_field=DurationField(),
        )
        summary_queryset = (
            records.values("enrollment_id")
            .annotate(
                sessions=Count("id", distinct=True),
                present=Count(
                    "id",
                    filter=Q(status__in=attended_statuses),
                    distinct=True,
                ),
                absent=Count(
                    "id",
                    filter=Q(status=AttendanceRecord.Status.ABSENT),
                    distinct=True,
                ),
                leave=Count(
                    "id",
                    filter=Q(status=AttendanceRecord.Status.LEAVE),
                    distinct=True,
                ),
                attended_duration=Sum(
                    duration,
                    filter=Q(
                        status__in=attended_statuses,
                        segments__check_out__isnull=False,
                    ),
                ),
            )
            .order_by(
                "enrollment__student__first_name",
                "enrollment__student__last_name",
                "enrollment__enrollment_code",
            )
        )
        summary_page = _page(request, summary_queryset, "summary_page")
        summary_values = list(summary_page.object_list)
        enrollment_ids = [item["enrollment_id"] for item in summary_values]
        enrollments = {
            enrollment.pk: enrollment
            for enrollment in scope_enrollment_queryset(
                Enrollment.objects.select_related("student", "course", "branch"),
                user=request.user,
            ).filter(pk__in=enrollment_ids)
        }
        summary_page.object_list = [
            SimpleNamespace(
                enrollment=enrollments[item["enrollment_id"]],
                sessions=item["sessions"],
                present=item["present"],
                absent=item["absent"],
                leave=item["leave"],
                seconds=(
                    item["attended_duration"].total_seconds()
                    if item["attended_duration"]
                    else 0
                ),
                hours=_decimal_hours(item["attended_duration"]),
            )
            for item in summary_values
        ]
        records_page = _page(request, records, "attendance_page")
        total_duration = records.aggregate(
            total=Sum(
                duration,
                filter=Q(
                    status__in=attended_statuses,
                    segments__check_out__isnull=False,
                ),
            )
        )["total"]
        context = self.get_context_data(**kwargs)
        context.update(
            {
                "form": form,
                "records": records_page,
                "records_page": records_page,
                "records_query": _pagination_query(request, "attendance_page"),
                "summary_rows": summary_page,
                "summary_page": summary_page,
                "summary_query": _pagination_query(request, "summary_page"),
                "total_hours": _decimal_hours(total_duration),
            }
        )
        return self.render_to_response(context)


class ProgressReportView(ReportPermissionMixin, TemplateView):
    permission_required = "reports.view_progress_reports"
    template_name = "reports/progress_report.html"

    def _result(self):
        form = ProgressReportFilterForm(self.request.GET, user=self.request.user)
        queryset = scope_enrollment_queryset(
            Enrollment.objects.select_related(
                "student", "course", "branch", "primary_trainer"
            ),
            user=self.request.user,
        )
        if not form.is_valid():
            return form, queryset.none()
        data = form.cleaned_data
        if data.get("branch"):
            queryset = queryset.filter(branch=data["branch"])
        if data.get("course"):
            queryset = queryset.filter(course=data["course"])
        if data.get("trainer"):
            queryset = queryset.filter(primary_trainer=data["trainer"])
        if data.get("status"):
            queryset = queryset.filter(status=data["status"])
        if data.get("completion_from"):
            queryset = queryset.filter(completion_date__gte=data["completion_from"])
        if data.get("completion_to"):
            queryset = queryset.filter(completion_date__lte=data["completion_to"])
        if data.get("q", "").strip():
            queryset = _search_enrollment(queryset, data["q"].strip())
        return form, queryset.order_by(
            "student__first_name", "student__last_name", "course__name"
        )

    @staticmethod
    def _rows(enrollments):
        enrollments = list(enrollments)
        summaries = progress_summaries(enrollments)
        return [
            SimpleNamespace(
                enrollment=enrollment,
                summary=summaries[enrollment.pk],
            )
            for enrollment in enrollments
        ]

    def get(self, request, *args, **kwargs):
        form, enrollments = self._result()
        if request.GET.get("export") == "csv" and form.is_valid():
            rows = self._rows(enrollments)
            return _csv_response(
                f"progress-report-{timezone.localdate():%Y%m%d}.csv",
                (
                    "Enrollment",
                    "Student",
                    "Course",
                    "Trainer",
                    "Enrollment status",
                    "Completion date",
                    "Completed topics",
                    "Active topics",
                    "Academic progress %",
                    "Attended hours",
                    "Training hours %",
                ),
                (
                    (
                        row.enrollment.enrollment_code,
                        row.enrollment.student.full_name,
                        row.enrollment.course.name,
                        row.enrollment.primary_trainer.full_name
                        if row.enrollment.primary_trainer
                        else "",
                        row.enrollment.get_status_display(),
                        row.enrollment.completion_date.strftime("%d-%m-%Y")
                        if row.enrollment.completion_date
                        else "",
                        row.summary.completed_topic_count,
                        row.summary.active_topic_count,
                        row.summary.academic_percentage
                        if row.summary.academic_percentage is not None
                        else "Not configured",
                        row.summary.attended_hours,
                        row.summary.training_hours_percentage
                        if row.summary.training_hours_percentage is not None
                        else "Not configured",
                    )
                    for row in rows
                ),
            )
        rows_page = _page(request, enrollments, "progress_page")
        rows_page.object_list = self._rows(rows_page.object_list)
        context = self.get_context_data(**kwargs)
        context.update(
            {
                "form": form,
                "rows": rows_page,
                "rows_page": rows_page,
                "rows_query": _pagination_query(request, "progress_page"),
            }
        )
        return self.render_to_response(context)


class FeeReportView(ReportPermissionMixin, TemplateView):
    permission_required = "reports.view_fee_reports"
    template_name = "reports/fee_report.html"

    def _result(self):
        request_data = _period_data(
            self.request.GET,
            "payment_from",
            "payment_to",
        )
        form = FeeReportFilterForm(request_data, user=self.request.user)
        accounts = scope_fee_account_queryset(
            FeeAccount.objects.with_totals().select_related(
                "enrollment__student",
                "enrollment__course",
                "enrollment__branch",
                "enrollment__student__category",
            ).prefetch_related("installments", "payments"),
            user=self.request.user,
        )
        payments = scope_payment_queryset(
            Payment.objects.select_related(
                "fee_account__enrollment__student",
                "fee_account__enrollment__course",
                "fee_account__enrollment__branch",
                "received_by",
            ),
            user=self.request.user,
        )
        if not form.is_valid():
            return form, [], payments.none()
        data = form.cleaned_data
        if data.get("branch"):
            accounts = accounts.filter(enrollment__branch=data["branch"])
            payments = payments.filter(fee_account__enrollment__branch=data["branch"])
        if data.get("course"):
            accounts = accounts.filter(enrollment__course=data["course"])
            payments = payments.filter(fee_account__enrollment__course=data["course"])
        if data.get("category"):
            accounts = accounts.filter(enrollment__student__category=data["category"])
            payments = payments.filter(
                fee_account__enrollment__student__category=data["category"]
            )
        if data.get("payment_from"):
            payments = payments.filter(payment_date__gte=data["payment_from"])
        if data.get("payment_to"):
            payments = payments.filter(payment_date__lte=data["payment_to"])
        if data.get("payment_mode"):
            payments = payments.filter(payment_mode=data["payment_mode"])
        term = data.get("q", "").strip()
        if term:
            matching_enrollments = _search_enrollment(
                scope_enrollment_queryset(
                    Enrollment.objects.all(),
                    user=self.request.user,
                ),
                term,
            ).values("pk")
            matching_receipts = payments.filter(
                Q(receipt_number__icontains=term)
                | Q(reference_number__icontains=term)
            )
            accounts = accounts.filter(
                Q(enrollment_id__in=matching_enrollments)
                | Q(pk__in=matching_receipts.values("fee_account_id"))
            )
            payments = payments.filter(
                Q(fee_account__enrollment_id__in=matching_enrollments)
                | Q(receipt_number__icontains=term)
                | Q(reference_number__icontains=term)
            )
        state = data.get("account_state")
        if state == "PAID":
            accounts = accounts.paid()
        elif state == "PARTIAL":
            accounts = accounts.partially_paid()
        elif state == "UNPAID":
            accounts = accounts.unpaid()
        elif state == "OUTSTANDING":
            accounts = accounts.outstanding()
        elif state in (DueState.OVERDUE, DueState.DUE_TODAY, DueState.DUE_SOON):
            accounts = filter_fee_accounts_by_due_state(accounts, state)
        accounts = decorate_fee_accounts(list(accounts.distinct()))
        if state in (DueState.OVERDUE, DueState.DUE_TODAY, DueState.DUE_SOON):
            # The ORM prefilter is intentionally broad for cumulative installment
            # allocation. The decorated service state is authoritative and keeps
            # e.g. an overdue account out of the narrower Due Today result.
            accounts = [account for account in accounts if account.due_state == state]
        return form, accounts, payments.order_by(
            "-payment_date", "-created_at", "-id"
        )

    def get(self, request, *args, **kwargs):
        form, accounts, payments = self._result()
        export = request.GET.get("export")
        if export == "accounts" and form.is_valid():
            return _csv_response(
                f"outstanding-fees-{timezone.localdate():%Y%m%d}.csv",
                (
                    "Enrollment",
                    "Student",
                    "Category",
                    "Course",
                    "Branch",
                    "Final fee",
                    "Paid",
                    "Balance",
                    "Fee status",
                    "Due state",
                ),
                (
                    (
                        account.enrollment.enrollment_code,
                        account.enrollment.student.full_name,
                        account.enrollment.student.category.name,
                        account.enrollment.course.name,
                        account.enrollment.branch.branch_name,
                        account.final_fee,
                        account.paid_total,
                        account.balance,
                        account.fee_status,
                        account.due_state,
                    )
                    for account in accounts
                ),
            )
        if export == "payments" and form.is_valid():
            return _csv_response(
                f"payment-history-{timezone.localdate():%Y%m%d}.csv",
                (
                    "Date",
                    "Receipt",
                    "Enrollment",
                    "Student",
                    "Course",
                    "Branch",
                    "Mode",
                    "Reference",
                    "Amount",
                    "Status",
                    "Received by",
                ),
                (
                    (
                        payment.payment_date.strftime("%d-%m-%Y"),
                        payment.receipt_number,
                        payment.fee_account.enrollment.enrollment_code,
                        payment.fee_account.enrollment.student.full_name,
                        payment.fee_account.enrollment.course.name,
                        payment.fee_account.enrollment.branch.branch_name,
                        payment.get_payment_mode_display(),
                        payment.reference_number,
                        payment.amount,
                        payment.get_status_display(),
                        payment.received_by.get_username(),
                    )
                    for payment in payments
                ),
            )
        collected = (
            payments.filter(status=Payment.Status.ACTIVE).aggregate(
                total=Sum("amount")
            )["total"]
            or Decimal("0.00")
        )
        total_balance = sum(
            (account.balance for account in accounts), Decimal("0.00")
        )
        accounts_page = _page(request, accounts, "accounts_page")
        payments_page = _page(request, payments, "payments_page")
        context = self.get_context_data(**kwargs)
        context.update(
            {
                "form": form,
                "accounts": accounts_page,
                "accounts_page": accounts_page,
                "accounts_query": _pagination_query(request, "accounts_page"),
                "payments": payments_page,
                "payments_page": payments_page,
                "payments_query": _pagination_query(request, "payments_page"),
                "collected": collected,
                "total_balance": total_balance,
            }
        )
        return self.render_to_response(context)
