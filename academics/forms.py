from django import forms

from .models import Course, CourseModule, CourseTopic


class BootstrapModelForm(forms.ModelForm):
    """Apply Bootstrap classes while preserving each field's existing widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            css_class = "form-check-input" if isinstance(
                field.widget, forms.CheckboxInput
            ) else "form-control"
            existing = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{existing} {css_class}".strip()


class CourseForm(BootstrapModelForm):
    class Meta:
        model = Course
        fields = (
            "course_code",
            "name",
            "description",
            "approximate_duration_text",
            "planned_training_hours",
            "default_fee",
            "is_active",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "planned_training_hours": forms.NumberInput(
                attrs={"min": "0", "step": "0.25"}
            ),
            "default_fee": forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
        }

    def clean_course_code(self):
        return Course.normalize_course_code(self.cleaned_data["course_code"])


class CourseModuleForm(BootstrapModelForm):
    def __init__(self, *args, course=None, **kwargs):
        self.course = course or getattr(kwargs.get("instance"), "course", None)
        super().__init__(*args, **kwargs)

    class Meta:
        model = CourseModule
        fields = ("title", "description", "sequence", "is_active")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "sequence": forms.NumberInput(attrs={"min": "1", "step": "1"}),
        }

    def clean_sequence(self):
        sequence = self.cleaned_data["sequence"]
        if self.course:
            existing = CourseModule.objects.filter(
                course=self.course,
                sequence=sequence,
            ).exclude(pk=self.instance.pk)
            if existing.exists():
                raise forms.ValidationError(
                    "This sequence number is already used in this course."
                )
        return sequence


class CourseTopicForm(BootstrapModelForm):
    def __init__(self, *args, module=None, **kwargs):
        self.module = module or getattr(kwargs.get("instance"), "module", None)
        super().__init__(*args, **kwargs)

    class Meta:
        model = CourseTopic
        fields = (
            "title",
            "description",
            "sequence",
            "estimated_hours",
            "is_active",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "sequence": forms.NumberInput(attrs={"min": "1", "step": "1"}),
            "estimated_hours": forms.NumberInput(
                attrs={"min": "0", "step": "0.25"}
            ),
        }

    def clean_sequence(self):
        sequence = self.cleaned_data["sequence"]
        if self.module:
            existing = CourseTopic.objects.filter(
                module=self.module,
                sequence=sequence,
            ).exclude(pk=self.instance.pk)
            if existing.exists():
                raise forms.ValidationError(
                    "This sequence number is already used in this module."
                )
        return sequence
