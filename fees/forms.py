from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.forms import BaseFormSet, formset_factory
from django.utils import timezone

from .models import MONEY_ZERO, Payment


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


class PaymentForm(BootstrapFormMixin, forms.Form):
    amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
    )
    payment_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    payment_mode = forms.ChoiceField(choices=Payment.Mode.choices)
    reference_number = forms.CharField(max_length=100, required=False)
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, fee_account=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fee_account = fee_account
        self._apply_bootstrap_widgets()
        if not self.is_bound:
            self.initial.setdefault("payment_date", timezone.localdate())
        if fee_account is not None:
            balance = fee_account.get_balance()
            self.fields["amount"].widget.attrs["max"] = f"{balance:.2f}"
            self.fields["amount"].help_text = (
                f"Current outstanding balance: {balance:.2f}"
            )
        self.fields["reference_number"].help_text = (
            "Required for UPI, bank transfer, and card payments."
        )

    def clean_payment_date(self):
        payment_date = self.cleaned_data["payment_date"]
        if payment_date > timezone.localdate():
            raise forms.ValidationError("Payment date cannot be in the future.")
        return payment_date

    def clean_reference_number(self):
        return self.cleaned_data["reference_number"].strip()

    def clean_notes(self):
        return self.cleaned_data["notes"].strip()

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get("payment_mode")
        reference = cleaned.get("reference_number", "")
        if mode in (
            Payment.Mode.UPI,
            Payment.Mode.BANK_TRANSFER,
            Payment.Mode.CARD,
        ) and not reference:
            self.add_error(
                "reference_number",
                "A reference number is required for electronic payments.",
            )
        amount = cleaned.get("amount")
        if amount is not None and self.fee_account is not None:
            balance = self.fee_account.get_balance()
            if balance <= MONEY_ZERO:
                self.add_error("amount", "This fee account is already paid.")
            elif amount > balance:
                self.add_error(
                    "amount",
                    f"Payment cannot exceed the outstanding balance of {balance:.2f}.",
                )
        return cleaned


class VoidPaymentForm(BootstrapFormMixin, forms.Form):
    reason = forms.CharField(
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Explain the correction. The original receipt remains in history.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_widgets()

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise forms.ValidationError("A reason is required to void a payment.")
        return reason


class InstallmentRowForm(BootstrapFormMixin, forms.Form):
    title = forms.CharField(max_length=120, required=False)
    due_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    amount = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        widget=forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_widgets()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("DELETE"):
            return cleaned
        has_content = any(
            cleaned.get(field) not in (None, "")
            for field in ("title", "due_date", "amount", "notes")
        )
        if not has_content:
            return cleaned
        if cleaned.get("due_date") is None:
            self.add_error("due_date", "A due date is required for this installment.")
        if cleaned.get("amount") is None:
            self.add_error("amount", "An amount is required for this installment.")
        return cleaned


class BaseInstallmentPlanFormSet(BaseFormSet):
    def __init__(self, *args, fee_account=None, **kwargs):
        self.fee_account = fee_account
        super().__init__(*args, **kwargs)

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        items = self.cleaned_items()
        if not items:
            return

        previous_due_date = None
        total = MONEY_ZERO
        for item in items:
            due_date = item["due_date"]
            if previous_due_date is not None and due_date < previous_due_date:
                raise ValidationError(
                    "Installment due dates must be in chronological order."
                )
            previous_due_date = due_date
            total += item["amount"]

        if self.fee_account is not None and total != self.fee_account.final_fee:
            raise ValidationError(
                f"Installments must total the final fee of "
                f"{self.fee_account.final_fee:.2f}."
            )

    def cleaned_items(self):
        items = []
        for form in self.forms:
            if not hasattr(form, "cleaned_data"):
                continue
            cleaned = form.cleaned_data
            if cleaned.get("DELETE"):
                continue
            if cleaned.get("due_date") is None and cleaned.get("amount") is None:
                continue
            items.append(
                {
                    "title": (cleaned.get("title") or "").strip(),
                    "due_date": cleaned.get("due_date"),
                    "amount": cleaned.get("amount"),
                    "notes": (cleaned.get("notes") or "").strip(),
                }
            )
        return items


InstallmentPlanFormSet = formset_factory(
    InstallmentRowForm,
    formset=BaseInstallmentPlanFormSet,
    extra=3,
    can_delete=True,
    max_num=24,
    validate_max=True,
)
