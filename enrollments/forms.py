from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from academics.models import Course
from core.models import Branch
from staff.models import Staff
from students.models import Student
from fees.services import validate_enrollment_fee_terms_change

from .access import branches_for_user, get_enrollment_access_scope
from .models import (
    Enrollment,
    ScheduleException,
    ScheduleTemplate,
    ScheduleTemplateRow,
    StudentSchedule,
)


class BootstrapFormMixin:
    def _apply_bootstrap_widgets(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                css_class = "form-check-input"
            elif isinstance(widget, forms.Select):
                css_class = "form-select"
            else:
                css_class = "form-control"
            widget.attrs["class"] = " ".join(
                value for value in (widget.attrs.get("class"), css_class) if value
            )


class EnrollmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Enrollment
        fields = (
            "student",
            "course",
            "branch",
            "join_date",
            "expected_completion_date",
            "completion_date",
            "primary_trainer",
            "status",
            "agreed_fee",
            "discount_amount",
            "certificate_status",
            "certificate_number",
            "certificate_issue_date",
            "notes",
        )
        widgets = {
            "join_date": forms.DateInput(attrs={"type": "date"}),
            "expected_completion_date": forms.DateInput(attrs={"type": "date"}),
            "completion_date": forms.DateInput(attrs={"type": "date"}),
            "certificate_issue_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        selected_student_id = kwargs.pop("selected_student_id", None)
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_widgets()

        scope = get_enrollment_access_scope(user)
        branch_queryset = branches_for_user(user)
        if scope.is_global:
            branch_filter = Q(is_active=True)
            if self.instance.pk:
                branch_filter |= Q(pk=self.instance.branch_id)
            branch_queryset = branch_queryset.filter(branch_filter)
        self.fields["branch"].queryset = branch_queryset.order_by("branch_name")

        # Django admin instantiates this shared form without the public view's
        # selected_student_id keyword and retains its branch-filtered choices.
        # The public create flow always supplies the keyword and therefore
        # loads only the student selected through its paginated search step.
        student_filter = (
            Q(status=Student.Status.ACTIVE)
            if selected_student_id is None
            else Q(pk__in=())
        )
        if str(selected_student_id or "").isdecimal():
            student_filter |= Q(
                pk=int(selected_student_id),
                status=Student.Status.ACTIVE,
            )
        if self.instance.pk:
            student_filter |= Q(pk=self.instance.student_id)
        student_queryset = Student.objects.filter(student_filter)
        if not scope.is_global:
            if scope.branch_id is None:
                student_queryset = student_queryset.none()
            else:
                student_queryset = student_queryset.filter(branch_id=scope.branch_id)
        self.fields["student"].queryset = student_queryset.select_related(
            "branch"
        ).order_by("last_name", "first_name")

        course_filter = Q(is_active=True)
        if self.instance.pk:
            course_filter |= Q(pk=self.instance.course_id)
        self.fields["course"].queryset = Course.objects.filter(course_filter).order_by(
            "name"
        )

        trainer_filter = Q(status=Staff.Status.ACTIVE)
        if self.instance.pk and self.instance.primary_trainer_id:
            trainer_filter |= Q(pk=self.instance.primary_trainer_id)
        trainer_queryset = Staff.objects.filter(trainer_filter)
        if not scope.is_global:
            if scope.branch_id is None:
                trainer_queryset = trainer_queryset.none()
            else:
                trainer_queryset = trainer_queryset.filter(branch_id=scope.branch_id)
        self.fields["primary_trainer"].queryset = trainer_queryset.select_related(
            "branch"
        ).order_by("first_name", "last_name")

        self.fields["student"].label_from_instance = (
            lambda student: f"{student.student_code} - {student.full_name}"
        )
        self.fields["student"].help_text = (
            "Student choices are loaded from the paginated search step to keep "
            "large directories responsive."
        )
        self.fields["course"].label_from_instance = (
            lambda course: f"{course.course_code} - {course.name}"
        )
        self.fields["primary_trainer"].label_from_instance = (
            lambda trainer: f"{trainer.staff_code} - {trainer.full_name}"
        )
        self.fields["agreed_fee"].help_text = (
            "This fee is snapshotted for the enrollment and will not follow later "
            "course fee changes."
        )
        self.fields["discount_amount"].help_text = (
            "Final fee is calculated automatically as agreed fee minus discount."
        )

    def clean(self):
        cleaned_data = super().clean()
        agreed_fee = cleaned_data.get("agreed_fee")
        discount_amount = cleaned_data.get("discount_amount")
        if self.instance.pk and agreed_fee is not None and discount_amount is not None:
            try:
                validate_enrollment_fee_terms_change(
                    self.instance,
                    agreed_fee=agreed_fee,
                    discount_amount=discount_amount,
                )
            except ValidationError as error:
                if hasattr(error, "message_dict"):
                    for field_name, error_messages in error.message_dict.items():
                        target = field_name if field_name in self.fields else None
                        for message in error_messages:
                            self.add_error(target, message)
                else:
                    self.add_error(None, error)
        return cleaned_data


class StudentScheduleForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = StudentSchedule
        fields = (
            "day_of_week",
            "start_time",
            "end_time",
            "effective_from",
            "effective_until",
            "is_active",
            "notes",
        )
        widgets = {
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
            "effective_from": forms.DateInput(attrs={"type": "date"}),
            "effective_until": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_widgets()


class ScheduleExceptionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ScheduleException
        fields = (
            "exception_type",
            "source_schedule",
            "original_date",
            "target_date",
            "new_start_time",
            "new_end_time",
            "reason",
        )
        widgets = {
            "original_date": forms.DateInput(attrs={"type": "date"}),
            "target_date": forms.DateInput(attrs={"type": "date"}),
            "new_start_time": forms.TimeInput(attrs={"type": "time"}),
            "new_end_time": forms.TimeInput(attrs={"type": "time"}),
            "reason": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "source_schedule": "Required for Cancelled and Rescheduled exceptions.",
            "original_date": "Required for Cancelled and Rescheduled exceptions.",
            "target_date": "Required for Rescheduled and Extra sessions.",
            "new_start_time": "Required for Rescheduled and Extra sessions.",
            "new_end_time": "Required for Rescheduled and Extra sessions.",
        }

    def __init__(self, *args, **kwargs):
        enrollment = kwargs.pop("enrollment", None)
        super().__init__(*args, **kwargs)
        if enrollment is None and self.instance.pk:
            enrollment = self.instance.enrollment
        source_queryset = StudentSchedule.objects.none()
        if enrollment is not None:
            source_filter = Q(is_active=True)
            if self.instance.pk and self.instance.source_schedule_id:
                source_filter |= Q(pk=self.instance.source_schedule_id)
            source_queryset = StudentSchedule.objects.filter(
                source_filter,
                enrollment=enrollment,
            )
        self.fields["source_schedule"].queryset = source_queryset.select_related(
            "enrollment"
        )
        self._apply_bootstrap_widgets()


class ExpectedSessionsFilterForm(BootstrapFormMixin, forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    branch = forms.ModelChoiceField(queryset=Branch.objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        self.fields["branch"].queryset = branches_for_user(user).order_by(
            "branch_name"
        )
        self.fields["branch"].empty_label = "All accessible branches"
        if not self.is_bound:
            self.initial.setdefault("date", timezone.localdate())
        self._apply_bootstrap_widgets()


class ScheduleTemplateForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ScheduleTemplate
        fields = ("name", "description", "is_active")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_widgets()

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        duplicate = ScheduleTemplate.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise forms.ValidationError("A schedule template with this name exists.")
        return name


class ScheduleTemplateRowForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ScheduleTemplateRow
        fields = (
            "day_of_week",
            "start_time",
            "end_time",
            "sequence",
            "is_active",
        )
        widgets = {
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_widgets()


class ApplyScheduleTemplateForm(BootstrapFormMixin, forms.Form):
    template = forms.ModelChoiceField(queryset=ScheduleTemplate.objects.none())
    effective_from = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    effective_until = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["template"].queryset = ScheduleTemplate.objects.filter(
            is_active=True,
            rows__is_active=True,
        ).distinct()
        self._apply_bootstrap_widgets()

    def clean(self):
        cleaned_data = super().clean()
        effective_from = cleaned_data.get("effective_from")
        effective_until = cleaned_data.get("effective_until")
        if effective_from and effective_until and effective_until < effective_from:
            self.add_error(
                "effective_until",
                "Effective-until date cannot be before effective-from date.",
            )
        return cleaned_data
