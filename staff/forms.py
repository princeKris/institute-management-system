from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from core.models import Branch

from .access import is_protected_login
from .models import Staff


class StaffForm(forms.ModelForm):
    class Meta:
        model = Staff
        fields = (
            "staff_code",
            "first_name",
            "last_name",
            "phone",
            "email",
            "address",
            "designation",
            "joining_date",
            "qualification",
            "specialization",
            "photo",
            "branch",
            "user",
        )
        widgets = {
            "address": forms.Textarea(attrs={"rows": 3}),
            "joining_date": forms.DateInput(attrs={"type": "date"}),
            "photo": forms.ClearableFileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
        }

    def __init__(
        self,
        *args,
        branch_restricted=False,
        allowed_branch_id=None,
        can_manage_user_links=False,
        can_manage_protected_logins=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        if branch_restricted:
            self.fields["branch"].queryset = Branch.objects.filter(
                pk=allowed_branch_id
            ).order_by("branch_name")
            self.fields["branch"].error_messages["invalid_choice"] = (
                "Select the branch assigned to your staff profile."
            )
        else:
            current_branch_id = self.instance.branch_id if self.instance.pk else None
            self.fields["branch"].queryset = Branch.objects.filter(
                Q(is_active=True) | Q(pk=current_branch_id)
            ).order_by("branch_name")

        current_user = self.instance.user if self.instance.pk else None
        if can_manage_user_links and not (
            is_protected_login(current_user) and not can_manage_protected_logins
        ):
            user_model = get_user_model()
            current_user_id = self.instance.user_id if self.instance.pk else None
            user_queryset = user_model.objects.filter(
                Q(staff_profile__isnull=True) | Q(pk=current_user_id)
            )
            if not can_manage_protected_logins:
                user_queryset = user_queryset.exclude(
                    Q(is_superuser=True)
                    | Q(groups__name="Super Administrator")
                )
            self.fields["user"].queryset = user_queryset.distinct().order_by(
                "username"
            )
            self.fields["user"].empty_label = "No linked login account"
        else:
            # Staff master-data permissions must not silently grant account control.
            self.fields.pop("user")

        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault("class", "form-select")
            elif isinstance(field.widget, forms.ClearableFileInput):
                field.widget.attrs.setdefault("class", "form-control")
            else:
                field.widget.attrs.setdefault("class", "form-control")

    def clean_staff_code(self):
        return self.cleaned_data["staff_code"].strip().upper()

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        content_type = getattr(photo, "content_type", None)
        allowed_types = {"image/jpeg", "image/png", "image/webp"}
        if photo and content_type and content_type.lower() not in allowed_types:
            raise forms.ValidationError("Upload a JPG, PNG, or WebP image.")
        return photo
