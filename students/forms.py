from django import forms
from django.db.models import Q

from core.models import Branch

from .access import branches_for_user, get_student_access_scope
from .models import Student, StudentCategory


class BootstrapModelForm(forms.ModelForm):
    """Apply Bootstrap controls without coupling individual widgets to templates."""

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


class StudentCategoryForm(BootstrapModelForm):
    class Meta:
        model = StudentCategory
        fields = ("name", "description", "is_active")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        duplicate = StudentCategory.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise forms.ValidationError("A category with this name already exists.")
        return name


class StudentForm(BootstrapModelForm):
    class Meta:
        model = Student
        fields = (
            "reference_number",
            "first_name",
            "last_name",
            "date_of_birth",
            "gender",
            "phone",
            "alternate_phone",
            "email",
            "address_line_1",
            "address_line_2",
            "city",
            "state",
            "pincode",
            "category",
            "qualification",
            "institution_name",
            "company_name",
            "occupation",
            "guardian_name",
            "guardian_phone",
            "photo",
            "branch",
            "joining_date",
            "status",
            "notes",
        )
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}),
            "joining_date": forms.DateInput(attrs={"type": "date"}),
            "address_line_1": forms.TextInput(
                attrs={"placeholder": "House/building and street"}
            ),
            "address_line_2": forms.TextInput(
                attrs={"placeholder": "Area or landmark (optional)"}
            ),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        category_filter = Q(is_active=True)
        if self.instance.pk:
            category_filter |= Q(pk=self.instance.category_id)

        self.fields["category"].queryset = StudentCategory.objects.filter(
            category_filter
        ).order_by("name")

        scope = get_student_access_scope(user)
        branch_queryset = branches_for_user(user)
        if scope.is_global:
            branch_filter = Q(is_active=True)
            if self.instance.pk:
                branch_filter |= Q(pk=self.instance.branch_id)
            branch_queryset = branch_queryset.filter(branch_filter)
        self.fields["branch"].queryset = branch_queryset.order_by("branch_name")
        self.fields["photo"].help_text = "JPEG, PNG, or WebP; maximum 5 MB."
        self.fields["status"].help_text = (
            "Master-record status. Inactive pauses schedule-based operations; "
            "Completed requires every course enrollment to be completed or closed."
        )
