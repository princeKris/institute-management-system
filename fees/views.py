from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, DecimalField, Prefetch, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.forms.utils import ErrorList
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View
from django.views.generic import DetailView, FormView, ListView, TemplateView

from academics.models import Course
from students.models import StudentCategory

from .access import (
    branches_for_user,
    scope_fee_account_queryset,
    scope_payment_queryset,
)
from .forms import InstallmentPlanFormSet, PaymentForm, VoidPaymentForm
from .models import FeeAccount, FeeInstallment, MONEY_ZERO, Payment
from .services import (
    DueState,
    account_due_summary,
    decorate_fee_accounts,
    filter_fee_accounts_by_due_state,
    record_payment,
    replace_installment_plan,
    void_payment,
)


REPORT_MONEY_FIELD = DecimalField(max_digits=16, decimal_places=2)


class FeePermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Anonymous users redirect to login; authenticated denials return 403."""


def _account_queryset_for(user):
    return scope_fee_account_queryset(
        FeeAccount.objects.with_totals().select_related(
            "enrollment__student__category",
            "enrollment__course",
            "enrollment__branch",
            "enrollment__primary_trainer",
        ),
        user=user,
    ).order_by("-enrollment__join_date", "-id")


def _payment_queryset_for(user):
    return scope_payment_queryset(
        Payment.objects.select_related(
            "fee_account__enrollment__student__category",
            "fee_account__enrollment__course",
            "fee_account__enrollment__branch",
            "received_by",
            "voided_by",
        ),
        user=user,
    )


def _add_validation_errors(form, error):
    if hasattr(error, "message_dict"):
        for field_name, errors in error.message_dict.items():
            target = field_name if field_name in form.fields else None
            for message in errors:
                form.add_error(target, message)
    else:
        for message in error.messages:
            form.add_error(None, message)


class AccountFilterMixin:
    outstanding_only = False

    def get_queryset(self):
        queryset = _account_queryset_for(self.request.user)
        if self.outstanding_only:
            queryset = queryset.filter(balance__gt=MONEY_ZERO)

        self.query = self.request.GET.get("q", "").strip()[:100]
        self.fee_status = self.request.GET.get("status", "").strip().upper()
        self.due_filter = self.request.GET.get("due", "").strip().upper()
        self.branch_filter = self.request.GET.get("branch", "").strip()
        self.course_filter = self.request.GET.get("course", "").strip()
        self.category_filter = self.request.GET.get("category", "").strip()

        for term in self.query.split():
            queryset = queryset.filter(
                Q(enrollment__enrollment_code__icontains=term)
                | Q(enrollment__student__student_code__icontains=term)
                | Q(enrollment__student__reference_number__icontains=term)
                | Q(enrollment__student__first_name__icontains=term)
                | Q(enrollment__student__last_name__icontains=term)
                | Q(enrollment__student__phone__icontains=term)
                | Q(enrollment__course__course_code__icontains=term)
                | Q(enrollment__course__name__icontains=term)
            )
        if self.fee_status == "PAID":
            queryset = queryset.filter(balance=MONEY_ZERO)
        elif self.fee_status == "PARTIALLY_PAID":
            queryset = queryset.filter(
                paid_total__gt=MONEY_ZERO,
                balance__gt=MONEY_ZERO,
            )
        elif self.fee_status == "UNPAID":
            queryset = queryset.filter(
                paid_total=MONEY_ZERO,
                final_fee__gt=MONEY_ZERO,
            )
        elif self.fee_status == "OUTSTANDING":
            queryset = queryset.filter(balance__gt=MONEY_ZERO)
        else:
            self.fee_status = ""

        if self.due_filter in (
            DueState.OVERDUE,
            DueState.DUE_TODAY,
            DueState.DUE_SOON,
        ):
            queryset = filter_fee_accounts_by_due_state(
                queryset,
                self.due_filter,
            )
        else:
            self.due_filter = ""

        if self.branch_filter.isdecimal():
            queryset = queryset.filter(
                enrollment__branch_id=int(self.branch_filter)
            )
        else:
            self.branch_filter = ""
        if self.course_filter.isdecimal():
            queryset = queryset.filter(
                enrollment__course_id=int(self.course_filter)
            )
        else:
            self.course_filter = ""
        if self.category_filter.isdecimal():
            queryset = queryset.filter(
                enrollment__student__category_id=int(self.category_filter)
            )
        else:
            self.category_filter = ""
        return queryset.prefetch_related(
            Prefetch(
                "installments",
                queryset=FeeInstallment.objects.order_by(
                    "due_date", "installment_number", "id"
                ),
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context[self.context_object_name] = decorate_fee_accounts(
            context[self.context_object_name]
        )
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "query": self.query,
                "fee_status": self.fee_status,
                "due_filter": self.due_filter,
                "branch_filter": self.branch_filter,
                "course_filter": self.course_filter,
                "category_filter": self.category_filter,
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "courses": Course.objects.order_by("name"),
                "categories": StudentCategory.objects.order_by("name"),
                "query_string": query_params.urlencode(),
                "due_soon_days": 7,
            }
        )
        return context


class FeeAccountListView(AccountFilterMixin, FeePermissionMixin, ListView):
    model = FeeAccount
    permission_required = "fees.view_feeaccount"
    template_name = "fees/account_list.html"
    context_object_name = "accounts"
    paginate_by = 20


class OutstandingFeeListView(AccountFilterMixin, FeePermissionMixin, ListView):
    model = FeeAccount
    permission_required = "fees.view_feeaccount"
    template_name = "fees/outstanding_list.html"
    context_object_name = "accounts"
    paginate_by = 20
    outstanding_only = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        total = self.object_list.aggregate(
            total=Coalesce(
                Sum("balance"),
                Value(MONEY_ZERO),
                output_field=REPORT_MONEY_FIELD,
            )
        )["total"]
        context["outstanding_total"] = total
        return context


class FeeAccountDetailView(FeePermissionMixin, DetailView):
    model = FeeAccount
    permission_required = "fees.view_feeaccount"
    template_name = "fees/account_detail.html"
    context_object_name = "account"

    def get_queryset(self):
        return _account_queryset_for(self.request.user).prefetch_related(
            Prefetch(
                "installments",
                queryset=FeeInstallment.objects.order_by(
                    "due_date", "installment_number", "id"
                ),
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["fee_status"] = self.object.get_fee_status()
        context["due_summary"] = account_due_summary(
            self.object,
            paid_total=self.object.get_paid_total(),
        )
        if self.request.user.has_perm("fees.view_payment"):
            context["payments"] = _payment_queryset_for(
                self.request.user
            ).filter(fee_account=self.object)
        else:
            context["payments"] = None
        return context


class CollectPaymentSearchView(FeePermissionMixin, TemplateView):
    permission_required = ("fees.view_feeaccount", "fees.add_payment")
    template_name = "fees/collect_search.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query = self.request.GET.get("q", "").strip()[:100]
        queryset = _account_queryset_for(self.request.user).filter(
            balance__gt=MONEY_ZERO
        )
        if query:
            for term in query.split():
                queryset = queryset.filter(
                    Q(enrollment__enrollment_code__icontains=term)
                    | Q(enrollment__student__student_code__icontains=term)
                    | Q(enrollment__student__reference_number__icontains=term)
                    | Q(enrollment__student__first_name__icontains=term)
                    | Q(enrollment__student__last_name__icontains=term)
                    | Q(enrollment__student__phone__icontains=term)
                )
        else:
            queryset = queryset.none()
        paginator = Paginator(queryset, 20)
        page = paginator.get_page(self.request.GET.get("page"))
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "query": query,
                "accounts": page.object_list,
                "page_obj": page,
                "paginator": paginator,
                "is_paginated": page.has_other_pages(),
                "query_string": query_params.urlencode(),
            }
        )
        return context


class PaymentCreateView(FeePermissionMixin, FormView):
    permission_required = ("fees.view_feeaccount", "fees.add_payment")
    form_class = PaymentForm
    template_name = "fees/payment_form.html"
    account = None

    def get_account(self):
        if self.account is None:
            self.account = get_object_or_404(
                _account_queryset_for(self.request.user),
                pk=self.kwargs["account_pk"],
            )
        return self.account

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["fee_account"] = self.get_account()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["account"] = self.get_account()
        return context

    def form_valid(self, form):
        account = self.get_account()
        try:
            payment = record_payment(
                account,
                amount=form.cleaned_data["amount"],
                payment_date=form.cleaned_data["payment_date"],
                payment_mode=form.cleaned_data["payment_mode"],
                reference_number=form.cleaned_data["reference_number"],
                notes=form.cleaned_data["notes"],
                actor=self.request.user,
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(
            self.request,
            f"Payment recorded as receipt {payment.receipt_number}.",
        )
        return redirect(payment)


class PaymentHistoryView(FeePermissionMixin, ListView):
    model = Payment
    permission_required = "fees.view_payment"
    template_name = "fees/payment_list.html"
    context_object_name = "payments"
    paginate_by = 25

    def get_queryset(self):
        queryset = _payment_queryset_for(self.request.user)
        self.query = self.request.GET.get("q", "").strip()[:100]
        self.mode_filter = self.request.GET.get("mode", "").strip().upper()
        self.status_filter = self.request.GET.get("status", "").strip().upper()
        self.branch_filter = self.request.GET.get("branch", "").strip()
        self.course_filter = self.request.GET.get("course", "").strip()
        self.date_from_raw = self.request.GET.get("date_from", "").strip()
        self.date_to_raw = self.request.GET.get("date_to", "").strip()
        self.date_from = parse_date(self.date_from_raw)
        self.date_to = parse_date(self.date_to_raw)

        for term in self.query.split():
            queryset = queryset.filter(
                Q(receipt_number__icontains=term)
                | Q(reference_number__icontains=term)
                | Q(fee_account__enrollment__enrollment_code__icontains=term)
                | Q(fee_account__enrollment__student__student_code__icontains=term)
                | Q(fee_account__enrollment__student__first_name__icontains=term)
                | Q(fee_account__enrollment__student__last_name__icontains=term)
            )
        if self.mode_filter in Payment.Mode.values:
            queryset = queryset.filter(payment_mode=self.mode_filter)
        else:
            self.mode_filter = ""
        if self.status_filter in Payment.Status.values:
            queryset = queryset.filter(status=self.status_filter)
        else:
            self.status_filter = ""
        if self.branch_filter.isdecimal():
            queryset = queryset.filter(
                fee_account__enrollment__branch_id=int(self.branch_filter)
            )
        else:
            self.branch_filter = ""
        if self.course_filter.isdecimal():
            queryset = queryset.filter(
                fee_account__enrollment__course_id=int(self.course_filter)
            )
        else:
            self.course_filter = ""
        if self.date_from:
            queryset = queryset.filter(payment_date__gte=self.date_from)
        else:
            self.date_from_raw = ""
        if self.date_to:
            queryset = queryset.filter(payment_date__lte=self.date_to)
        else:
            self.date_to_raw = ""
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "query": self.query,
                "mode_filter": self.mode_filter,
                "status_filter": self.status_filter,
                "branch_filter": self.branch_filter,
                "course_filter": self.course_filter,
                "date_from": self.date_from_raw,
                "date_to": self.date_to_raw,
                "mode_choices": Payment.Mode.choices,
                "status_choices": Payment.Status.choices,
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "courses": Course.objects.order_by("name"),
                "query_string": query_params.urlencode(),
            }
        )
        return context


class PaymentReceiptView(FeePermissionMixin, DetailView):
    model = Payment
    permission_required = "fees.view_payment"
    template_name = "fees/payment_receipt.html"
    context_object_name = "payment"

    def get_queryset(self):
        return _payment_queryset_for(self.request.user)


class PaymentVoidView(FeePermissionMixin, FormView):
    permission_required = ("fees.view_payment", "fees.void_payment")
    form_class = VoidPaymentForm
    template_name = "fees/payment_void.html"
    payment = None

    def get_payment(self):
        if self.payment is None:
            self.payment = get_object_or_404(
                _payment_queryset_for(self.request.user),
                pk=self.kwargs["pk"],
            )
        return self.payment

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["payment"] = self.get_payment()
        return context

    def form_valid(self, form):
        try:
            result = void_payment(
                self.get_payment(),
                actor=self.request.user,
                reason=form.cleaned_data["reason"],
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        if result.changed:
            messages.success(
                self.request,
                f"Receipt {result.payment.receipt_number} was voided.",
            )
        else:
            messages.info(self.request, "That receipt was already void.")
        return redirect(result.payment)


class InstallmentPlanView(FeePermissionMixin, View):
    permission_required = "fees.view_feeaccount"
    template_name = "fees/installment_plan.html"
    account = None

    def get_account(self):
        if self.account is None:
            self.account = get_object_or_404(
                _account_queryset_for(self.request.user).prefetch_related(
                    "installments"
                ),
                pk=self.kwargs["pk"],
            )
        return self.account

    def _require_plan_permission(self):
        account = self.get_account()
        permission = (
            "fees.change_feeinstallment"
            if account.installments.exists()
            else "fees.add_feeinstallment"
        )
        if not self.request.user.has_perm(permission):
            raise PermissionDenied

    def _initial(self):
        return [
            {
                "title": installment.title,
                "due_date": installment.due_date,
                "amount": installment.amount,
                "notes": installment.notes,
            }
            for installment in self.get_account().installments.order_by(
                "due_date", "installment_number", "id"
            )
        ]

    def get(self, request, *args, **kwargs):
        self._require_plan_permission()
        formset = InstallmentPlanFormSet(
            initial=self._initial(),
            prefix="installments",
            fee_account=self.get_account(),
        )
        return self._render(formset)

    def post(self, request, *args, **kwargs):
        self._require_plan_permission()
        formset = InstallmentPlanFormSet(
            request.POST,
            prefix="installments",
            fee_account=self.get_account(),
        )
        if formset.is_valid():
            try:
                replace_installment_plan(
                    self.get_account(),
                    formset.cleaned_items(),
                    actor=request.user,
                )
            except ValidationError as error:
                formset._non_form_errors = ErrorList(error.messages)
            else:
                messages.success(request, "Installment plan was updated.")
                return redirect(self.get_account())
        return self._render(formset)

    def _render(self, formset):
        from django.shortcuts import render

        return render(
            self.request,
            self.template_name,
            {
                "account": self.get_account(),
                "formset": formset,
                "plan_frozen": self.get_account().payments.exists(),
            },
        )


class CollectionReportView(FeePermissionMixin, TemplateView):
    permission_required = ("fees.view_payment", "fees.view_fee_reports")
    template_name = "fees/collection_report.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        queryset = _payment_queryset_for(self.request.user).filter(
            status=Payment.Status.ACTIVE
        )
        today = timezone.localdate()
        default_from = today.replace(day=1)
        date_from_raw = self.request.GET.get("date_from", "").strip()
        date_to_raw = self.request.GET.get("date_to", "").strip()
        date_from = parse_date(date_from_raw) if date_from_raw else default_from
        date_to = parse_date(date_to_raw) if date_to_raw else today
        if date_from is None:
            date_from = default_from
            date_from_raw = ""
        if date_to is None:
            date_to = today
            date_to_raw = ""

        branch = self.request.GET.get("branch", "").strip()
        course = self.request.GET.get("course", "").strip()
        category = self.request.GET.get("category", "").strip()
        mode = self.request.GET.get("mode", "").strip().upper()
        group_by = self.request.GET.get("group_by", "day").strip().lower()
        if group_by not in ("day", "month", "course", "category", "branch"):
            group_by = "day"

        queryset = queryset.filter(
            payment_date__gte=date_from,
            payment_date__lte=date_to,
        )
        if branch.isdecimal():
            queryset = queryset.filter(
                fee_account__enrollment__branch_id=int(branch)
            )
        else:
            branch = ""
        if course.isdecimal():
            queryset = queryset.filter(
                fee_account__enrollment__course_id=int(course)
            )
        else:
            course = ""
        if category.isdecimal():
            queryset = queryset.filter(
                fee_account__enrollment__student__category_id=int(category)
            )
        else:
            category = ""
        if mode in Payment.Mode.values:
            queryset = queryset.filter(payment_mode=mode)
        else:
            mode = ""

        totals = queryset.aggregate(
            total=Coalesce(
                Sum("amount"),
                Value(MONEY_ZERO),
                output_field=REPORT_MONEY_FIELD,
            ),
            payment_count=Count("id"),
        )
        if group_by == "day":
            rows = queryset.values("payment_date").annotate(
                total=Sum("amount"), payment_count=Count("id")
            ).order_by("payment_date")
            group_rows = [
                {**row, "label": row["payment_date"].strftime("%d-%m-%Y")}
                for row in rows
            ]
        elif group_by == "month":
            rows = queryset.annotate(period=TruncMonth("payment_date")).values(
                "period"
            ).annotate(total=Sum("amount"), payment_count=Count("id")).order_by(
                "period"
            )
            group_rows = [
                {**row, "label": row["period"].strftime("%B %Y")}
                for row in rows
            ]
        else:
            fields = {
                "course": (
                    "fee_account__enrollment__course__course_code",
                    "fee_account__enrollment__course__name",
                ),
                "category": (
                    "fee_account__enrollment__student__category__name",
                ),
                "branch": (
                    "fee_account__enrollment__branch__branch_code",
                    "fee_account__enrollment__branch__branch_name",
                ),
            }[group_by]
            rows = queryset.values(*fields).annotate(
                total=Sum("amount"), payment_count=Count("id")
            ).order_by(*fields)
            group_rows = []
            for row in rows:
                values = [str(row[field]) for field in fields if row[field]]
                group_rows.append({**row, "label": " - ".join(values)})

        payment_page = Paginator(queryset, 25).get_page(
            self.request.GET.get("page")
        )
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "payments": payment_page.object_list,
                "page_obj": payment_page,
                "paginator": payment_page.paginator,
                "is_paginated": payment_page.has_other_pages(),
                "group_rows": group_rows,
                "total": totals["total"],
                "payment_count": totals["payment_count"],
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
                "branch_filter": branch,
                "course_filter": course,
                "category_filter": category,
                "mode_filter": mode,
                "group_by": group_by,
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "courses": Course.objects.order_by("name"),
                "categories": StudentCategory.objects.order_by("name"),
                "mode_choices": Payment.Mode.choices,
                "query_string": query_params.urlencode(),
            }
        )
        return context
