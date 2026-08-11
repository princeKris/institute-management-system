from django import forms

from academics.models import CourseTopic
from staff.models import Staff

from .models import AttendanceRecord, AttendanceTopic


class BootstrapFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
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


class CheckInForm(BootstrapFormMixin, forms.Form):
    trainer = forms.ModelChoiceField(
        queryset=Staff.objects.none(),
        required=False,
        empty_label="No trainer selected",
    )
    mark_as_late = forms.BooleanField(required=False)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, enrollment, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["trainer"].queryset = Staff.objects.filter(
            branch_id=enrollment.branch_id,
            status=Staff.Status.ACTIVE,
        ).order_by("first_name", "last_name", "staff_code")
        staff_profile = getattr(user, "staff_profile", None) if user else None
        if (
            staff_profile
            and staff_profile.branch_id == enrollment.branch_id
            and staff_profile.status == Staff.Status.ACTIVE
        ):
            self.initial.setdefault("trainer", staff_profile.pk)
        elif enrollment.primary_trainer_id:
            self.initial.setdefault("trainer", enrollment.primary_trainer_id)


class MarkStatusForm(BootstrapFormMixin, forms.Form):
    status = forms.ChoiceField(choices=AttendanceRecord.Status.choices)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))


class AttendanceCorrectionForm(BootstrapFormMixin, forms.Form):
    status = forms.ChoiceField(choices=AttendanceRecord.Status.choices)
    scheduled_start_snapshot = forms.TimeField(
        required=False,
        label="Scheduled start snapshot",
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    scheduled_end_snapshot = forms.TimeField(
        required=False,
        label="Scheduled end snapshot",
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    source = forms.ChoiceField(choices=AttendanceRecord.Source.choices)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required. This reason is stored in the immutable audit log.",
    )

    def __init__(self, *args, attendance_record=None, **kwargs):
        if attendance_record is not None and "initial" not in kwargs:
            kwargs["initial"] = {
                "status": attendance_record.status,
                "scheduled_start_snapshot": (
                    attendance_record.scheduled_start_snapshot
                ),
                "scheduled_end_snapshot": attendance_record.scheduled_end_snapshot,
                "source": attendance_record.source,
                "notes": attendance_record.notes,
            }
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("scheduled_start_snapshot")
        end = cleaned.get("scheduled_end_snapshot")
        if bool(start) != bool(end):
            self.add_error(
                "scheduled_end_snapshot",
                "Provide both snapshot times or leave both blank.",
            )
        elif start and end and end <= start:
            self.add_error(
                "scheduled_end_snapshot",
                "Scheduled end must be later than scheduled start.",
            )
        return cleaned


class AttendanceSegmentCorrectionForm(BootstrapFormMixin, forms.Form):
    check_in = forms.DateTimeField(
        label="Check-in",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=("%Y-%m-%dT%H:%M",),
    )
    check_out = forms.DateTimeField(
        required=False,
        label="Check-out",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=("%Y-%m-%dT%H:%M",),
    )
    trainer = forms.ModelChoiceField(
        queryset=Staff.objects.none(),
        required=False,
        empty_label="No trainer selected",
    )
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required. The reason and before/after values are audited.",
    )

    def __init__(self, *args, attendance_segment, **kwargs):
        if "initial" not in kwargs:
            from django.utils import timezone

            kwargs["initial"] = {
                "check_in": timezone.localtime(attendance_segment.check_in),
                "check_out": (
                    timezone.localtime(attendance_segment.check_out)
                    if attendance_segment.check_out
                    else None
                ),
                "trainer": attendance_segment.trainer_id,
                "notes": attendance_segment.notes,
            }
        super().__init__(*args, **kwargs)
        branch_id = attendance_segment.attendance_record.enrollment.branch_id
        trainer_filter = Staff.objects.filter(branch_id=branch_id)
        if attendance_segment.trainer_id:
            from django.db.models import Q

            trainer_filter = trainer_filter.filter(
                Q(status=Staff.Status.ACTIVE)
                | Q(pk=attendance_segment.trainer_id)
            )
        else:
            trainer_filter = trainer_filter.filter(status=Staff.Status.ACTIVE)
        self.fields["trainer"].queryset = trainer_filter.order_by(
            "first_name", "last_name", "staff_code"
        )

    def clean(self):
        cleaned = super().clean()
        check_in = cleaned.get("check_in")
        check_out = cleaned.get("check_out")
        if check_in and check_out and check_out <= check_in:
            self.add_error("check_out", "Check-out must be later than check-in.")
        return cleaned


class AttendanceTopicForm(BootstrapFormMixin, forms.Form):
    topic = forms.ModelChoiceField(queryset=CourseTopic.objects.none())
    coverage_status = forms.ChoiceField(choices=AttendanceTopic.CoverageStatus.choices)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, attendance_record, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["topic"].queryset = CourseTopic.objects.filter(
            module__course_id=attendance_record.enrollment.course_id,
            module__is_active=True,
            is_active=True,
        ).select_related("module").order_by(
            "module__sequence", "sequence", "id"
        )
