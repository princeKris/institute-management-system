from django import forms
from django.utils import timezone

from academics.models import Course
from core.models import Branch
from enrollments.access import branches_for_user, get_enrollment_access_scope
from enrollments.models import Enrollment, StudentSchedule
from fees.models import Payment
from staff.models import Staff
from students.models import Student, StudentCategory


class ReportFilterForm(forms.Form):
    """Shared presentation and branch-aware choice setup for report filters."""

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault("class", "form-select")
            else:
                field.widget.attrs.setdefault("class", "form-control")

    def clean(self):
        cleaned = super().clean()
        for start_name, end_name in (
            ("date_from", "date_to"),
            ("admission_from", "admission_to"),
            ("completion_from", "completion_to"),
            ("payment_from", "payment_to"),
        ):
            start = cleaned.get(start_name)
            end = cleaned.get(end_name)
            if start and end and end < start:
                self.add_error(end_name, "End date cannot be before start date.")
        return cleaned

    def _configure_common_choices(self):
        scope = get_enrollment_access_scope(self.user)
        # Reports are historical: deactivated branches and former trainers must
        # remain available as filters for records that still reference them.
        self.fields["branch"].queryset = branches_for_user(self.user).order_by(
            "branch_name"
        )
        trainer_queryset = Staff.objects.all()
        if not scope.is_global:
            if scope.branch_id is None:
                trainer_queryset = trainer_queryset.none()
            else:
                trainer_queryset = trainer_queryset.filter(branch_id=scope.branch_id)
        if "trainer" in self.fields:
            self.fields["trainer"].queryset = trainer_queryset.order_by(
                "first_name", "last_name"
            )


class StudentReportFilterForm(ReportFilterForm):
    q = forms.CharField(required=False, label="Search")
    status = forms.ChoiceField(
        required=False,
        choices=(("", "All statuses"), *Student.Status.choices),
    )
    category = forms.ModelChoiceField(
        required=False,
        queryset=StudentCategory.objects.none(),
        empty_label="All categories",
    )
    branch = forms.ModelChoiceField(
        required=False,
        queryset=Branch.objects.none(),
        empty_label="All branches",
    )
    course = forms.ModelChoiceField(
        required=False,
        queryset=Course.objects.none(),
        empty_label="All courses",
    )
    trainer = forms.ModelChoiceField(
        required=False,
        queryset=Staff.objects.none(),
        empty_label="All trainers",
    )
    enrollment_status = forms.ChoiceField(
        required=False,
        choices=(("", "All enrollment statuses"), *Enrollment.Status.choices),
    )
    schedule_day = forms.ChoiceField(
        required=False,
        choices=(("", "Any schedule day"), *StudentSchedule.Weekday.choices),
    )
    fee_status = forms.ChoiceField(
        required=False,
        choices=(
            ("", "Any fee status"),
            ("PAID", "Paid"),
            ("PARTIAL", "Partially paid"),
            ("UNPAID", "Unpaid"),
            ("OUTSTANDING", "Any outstanding"),
        ),
    )
    admission_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    admission_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = StudentCategory.objects.order_by("name")
        self.fields["course"].queryset = Course.objects.order_by("name")
        self._configure_common_choices()
        if not (
            self.user
            and (
                self.user.has_perm("fees.view_feeaccount")
                or self.user.has_perm("reports.view_fee_reports")
            )
        ):
            # A student-report permission must not become an indirect fee-data
            # permission. Trainers and receptionists have this field removed by
            # default, while accountants and explicitly-authorized roles retain it.
            self.fields.pop("fee_status", None)


class AttendanceReportFilterForm(ReportFilterForm):
    q = forms.CharField(required=False, label="Student / enrollment")
    date_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    branch = forms.ModelChoiceField(
        required=False,
        queryset=Branch.objects.none(),
        empty_label="All branches",
    )
    course = forms.ModelChoiceField(
        required=False,
        queryset=Course.objects.none(),
        empty_label="All courses",
    )
    status = forms.ChoiceField(required=False, choices=())

    def __init__(self, *args, **kwargs):
        from attendance.models import AttendanceRecord

        if not args and "data" not in kwargs and "initial" not in kwargs:
            today = timezone.localdate()
            kwargs["initial"] = {
                "date_from": today.replace(day=1),
                "date_to": today,
            }
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = Course.objects.order_by("name")
        self.fields["status"].choices = (
            ("", "All statuses"),
            *AttendanceRecord.Status.choices,
        )
        self._configure_common_choices()


class ProgressReportFilterForm(ReportFilterForm):
    q = forms.CharField(required=False, label="Student / enrollment")
    branch = forms.ModelChoiceField(
        required=False,
        queryset=Branch.objects.none(),
        empty_label="All branches",
    )
    course = forms.ModelChoiceField(
        required=False,
        queryset=Course.objects.none(),
        empty_label="All courses",
    )
    trainer = forms.ModelChoiceField(
        required=False,
        queryset=Staff.objects.none(),
        empty_label="All trainers",
    )
    status = forms.ChoiceField(
        required=False,
        choices=(("", "All enrollment statuses"), *Enrollment.Status.choices),
    )
    completion_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    completion_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = Course.objects.order_by("name")
        self._configure_common_choices()


class FeeReportFilterForm(ReportFilterForm):
    q = forms.CharField(required=False, label="Student / receipt")
    branch = forms.ModelChoiceField(
        required=False,
        queryset=Branch.objects.none(),
        empty_label="All branches",
    )
    course = forms.ModelChoiceField(
        required=False,
        queryset=Course.objects.none(),
        empty_label="All courses",
    )
    category = forms.ModelChoiceField(
        required=False,
        queryset=StudentCategory.objects.none(),
        empty_label="All categories",
    )
    account_state = forms.ChoiceField(
        required=False,
        choices=(
            ("", "All fee accounts"),
            ("PAID", "Paid"),
            ("PARTIAL", "Partially paid"),
            ("UNPAID", "Unpaid"),
            ("OUTSTANDING", "Any outstanding"),
            ("OVERDUE", "Overdue"),
            ("DUE_TODAY", "Due today"),
            ("DUE_SOON", "Due soon"),
        ),
    )
    payment_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    payment_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    payment_mode = forms.ChoiceField(
        required=False,
        choices=(("", "All payment modes"), *Payment.Mode.choices),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = Course.objects.order_by("name")
        self.fields["category"].queryset = StudentCategory.objects.order_by("name")
        self._configure_common_choices()
