from django.contrib import admin

from .access import (
    scope_fee_account_queryset,
    scope_installment_queryset,
    scope_payment_queryset,
)
from .models import FeeAccount, FeeInstallment, Payment


@admin.register(FeeAccount)
class FeeAccountAdmin(admin.ModelAdmin):
    list_display = (
        "enrollment",
        "agreed_fee",
        "discount_amount",
        "final_fee",
        "paid_total_display",
        "balance_display",
    )
    search_fields = (
        "enrollment__enrollment_code",
        "enrollment__student__student_code",
        "enrollment__student__first_name",
        "enrollment__student__last_name",
        "enrollment__course__name",
    )
    list_filter = ("enrollment__branch", "enrollment__course")
    list_select_related = (
        "enrollment__student",
        "enrollment__course",
        "enrollment__branch",
    )
    readonly_fields = (
        "enrollment",
        "agreed_fee",
        "discount_amount",
        "final_fee",
        "created_at",
        "updated_at",
    )

    def get_queryset(self, request):
        return scope_fee_account_queryset(
            super().get_queryset(request).with_totals(),
            user=request.user,
        )

    @admin.display(description="Paid")
    def paid_total_display(self, obj):
        return obj.paid_total

    @admin.display(description="Balance")
    def balance_display(self, obj):
        return obj.balance

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FeeInstallment)
class FeeInstallmentAdmin(admin.ModelAdmin):
    list_display = (
        "fee_account",
        "installment_number",
        "title",
        "due_date",
        "amount",
    )
    search_fields = (
        "fee_account__enrollment__enrollment_code",
        "fee_account__enrollment__student__student_code",
        "title",
    )
    list_filter = ("due_date", "fee_account__enrollment__branch")
    list_select_related = (
        "fee_account__enrollment__student",
        "fee_account__enrollment__course",
    )
    readonly_fields = (
        "fee_account",
        "installment_number",
        "title",
        "due_date",
        "amount",
        "notes",
        "created_at",
        "updated_at",
    )

    def get_queryset(self, request):
        return scope_installment_queryset(
            super().get_queryset(request),
            user=request.user,
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "receipt_number",
        "payment_date",
        "fee_account",
        "amount",
        "payment_mode",
        "status",
        "received_by",
    )
    search_fields = (
        "receipt_number",
        "reference_number",
        "fee_account__enrollment__enrollment_code",
        "fee_account__enrollment__student__student_code",
        "fee_account__enrollment__student__first_name",
        "fee_account__enrollment__student__last_name",
    )
    list_filter = (
        "status",
        "payment_mode",
        "payment_date",
        "fee_account__enrollment__branch",
    )
    list_select_related = (
        "fee_account__enrollment__student",
        "fee_account__enrollment__course",
        "received_by",
        "voided_by",
    )
    readonly_fields = tuple(
        field.name for field in Payment._meta.fields
    )
    date_hierarchy = "payment_date"

    def get_queryset(self, request):
        return scope_payment_queryset(
            super().get_queryset(request),
            user=request.user,
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
