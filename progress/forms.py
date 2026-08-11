from django import forms
from django.db.models import Q
from django.utils import timezone

from staff.models import Staff

from .models import EnrollmentTopicProgress


class TopicProgressUpdateForm(forms.ModelForm):
    class Meta:
        model = EnrollmentTopicProgress
        fields = (
            "status",
            "started_at",
            "completed_at",
            "last_trainer",
            "notes",
        )
        widgets = {
            "started_at": forms.DateInput(attrs={"type": "date"}),
            "completed_at": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        enrollment = kwargs.pop("enrollment", None)
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        enrollment = enrollment or getattr(self.instance, "enrollment", None)
        trainer_queryset = Staff.objects.none()
        if enrollment is not None:
            trainer_filter = Q(status=Staff.Status.ACTIVE)
            if self.instance.pk and self.instance.last_trainer_id:
                trainer_filter |= Q(pk=self.instance.last_trainer_id)
            trainer_queryset = Staff.objects.filter(
                trainer_filter,
                branch_id=enrollment.branch_id,
            )
        self.fields["last_trainer"].queryset = trainer_queryset.order_by(
            "first_name", "last_name"
        )
        self.fields["last_trainer"].label_from_instance = (
            lambda trainer: f"{trainer.staff_code} - {trainer.full_name}"
        )
        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                css_class = "form-select"
            else:
                css_class = "form-control"
            field.widget.attrs["class"] = css_class

    def clean(self):
        cleaned_data = super().clean()
        status = cleaned_data.get("status")
        today = timezone.localdate()
        if status == EnrollmentTopicProgress.Status.NOT_STARTED:
            cleaned_data["started_at"] = None
            cleaned_data["completed_at"] = None
        elif status == EnrollmentTopicProgress.Status.IN_PROGRESS:
            cleaned_data["started_at"] = (
                cleaned_data.get("started_at") or self.instance.started_at or today
            )
            cleaned_data["completed_at"] = None
        elif status == EnrollmentTopicProgress.Status.COMPLETED:
            cleaned_data["started_at"] = (
                cleaned_data.get("started_at") or self.instance.started_at or today
            )
            cleaned_data["completed_at"] = cleaned_data.get("completed_at") or today
        elif status == EnrollmentTopicProgress.Status.REVISIT_REQUIRED:
            cleaned_data["started_at"] = (
                cleaned_data.get("started_at") or self.instance.started_at or today
            )
            if cleaned_data.get("completed_at") is None:
                cleaned_data["completed_at"] = self.instance.completed_at
        return cleaned_data
