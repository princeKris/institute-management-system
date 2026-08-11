import threading
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from academics.models import Course
from audit.models import AuditLog
from core.models import Branch
from enrollments.models import Enrollment
from staff.models import Staff
from students.models import Student, StudentCategory

from .access import scope_fee_account_queryset, scope_payment_queryset
from .forms import InstallmentPlanFormSet, PaymentForm
from .models import (
    FeeAccount,
    FeeInstallment,
    FinancialRecordImmutableError,
    Payment,
)
from .services import (
    CollectionState,
    DueState,
    account_due_summary,
    create_fee_account,
    filter_fee_accounts_by_due_state,
    installment_states,
    record_payment,
    replace_installment_plan,
    sync_fee_account_from_enrollment,
    validate_enrollment_fee_terms_change,
    void_payment,
)


User = get_user_model()


class FeeFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.localdate()
        cls.branch = Branch.objects.create(
            branch_code="MAIN",
            branch_name="Main Branch",
        )
        cls.other_branch = Branch.objects.create(
            branch_code="NORTH",
            branch_name="North Branch",
        )
        cls.category = StudentCategory.objects.create(name="Job Seeker")
        cls.course = Course.objects.create(
            course_code="DCA",
            name="Diploma in Computer Applications",
            default_fee=Decimal("1000.00"),
        )
        cls.student = Student.objects.create(
            first_name="Anita",
            last_name="Rao",
            phone="9876543210",
            category=cls.category,
            branch=cls.branch,
        )
        cls.other_student = Student.objects.create(
            first_name="Bina",
            last_name="Das",
            phone="9876543211",
            category=cls.category,
            branch=cls.other_branch,
        )
        cls.enrollment = Enrollment.objects.create(
            student=cls.student,
            course=cls.course,
            branch=cls.branch,
            agreed_fee=Decimal("1000.00"),
            discount_amount=Decimal("100.00"),
        )
        cls.other_enrollment = Enrollment.objects.create(
            student=cls.other_student,
            course=cls.course,
            branch=cls.other_branch,
            agreed_fee=Decimal("800.00"),
            discount_amount=Decimal("0.00"),
        )
        cls.account = FeeAccount.objects.create(
            enrollment=cls.enrollment,
            agreed_fee=cls.enrollment.agreed_fee,
            discount_amount=cls.enrollment.discount_amount,
            final_fee=cls.enrollment.final_fee,
        )
        cls.other_account = FeeAccount.objects.create(
            enrollment=cls.other_enrollment,
            agreed_fee=cls.other_enrollment.agreed_fee,
            discount_amount=cls.other_enrollment.discount_amount,
            final_fee=cls.other_enrollment.final_fee,
        )
        cls.superuser = User.objects.create_superuser(
            username="finance-root",
            email="root@example.test",
            password="safe-pass-123",
        )

    @classmethod
    def create_enrollment(cls, *, code_suffix, branch=None, final_fee="500.00"):
        branch = branch or cls.branch
        student = Student.objects.create(
            first_name=f"Student {code_suffix}",
            phone=f"90000{int(code_suffix):05d}"[-10:],
            category=cls.category,
            branch=branch,
        )
        return Enrollment.objects.create(
            student=student,
            course=cls.course,
            branch=branch,
            agreed_fee=Decimal(final_fee),
            discount_amount=Decimal("0.00"),
        )

    @classmethod
    def grant_permissions(cls, user, *codenames):
        permissions = Permission.objects.filter(
            content_type__app_label="fees",
            codename__in=codenames,
        )
        user.user_permissions.add(*permissions)
        for cache_name in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
            if hasattr(user, cache_name):
                delattr(user, cache_name)

    @classmethod
    def branch_user(cls, username, branch, *permissions, group="Accountant"):
        user = User.objects.create_user(username=username, password="safe-pass-123")
        user.groups.add(Group.objects.get_or_create(name=group)[0])
        Staff.objects.create(
            staff_code=f"STF-{username.upper()}",
            user=user,
            first_name=username.title(),
            phone="9123456789",
            designation=group,
            joining_date=cls.today,
            branch=branch,
        )
        cls.grant_permissions(user, *permissions)
        return user

    @classmethod
    def direct_payment(
        cls,
        account=None,
        *,
        amount="100.00",
        receipt="RCP-2026-TEST0001",
        status=Payment.Status.ACTIVE,
        actor=None,
    ):
        account = account or cls.account
        actor = actor or cls.superuser
        kwargs = {}
        if status == Payment.Status.VOID:
            kwargs = {
                "void_reason": "Test correction",
                "voided_by": actor,
                "voided_at": timezone.now(),
            }
        return Payment.objects.create(
            fee_account=account,
            receipt_number=receipt,
            payment_date=cls.today,
            amount=Decimal(amount),
            payment_mode=Payment.Mode.CASH,
            received_by=actor,
            status=status,
            **kwargs,
        )


class FeeModelTests(FeeFixtureMixin, TestCase):
    def test_fee_account_is_one_to_one_and_calculates_final_fee(self):
        self.assertEqual(self.account.final_fee, Decimal("900.00"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FeeAccount.objects.create(
                    enrollment=self.enrollment,
                    agreed_fee=Decimal("1000.00"),
                    discount_amount=Decimal("0.00"),
                    final_fee=Decimal("1000.00"),
                )

    def test_course_fee_change_does_not_change_historical_snapshots(self):
        self.course.default_fee = Decimal("2500.00")
        self.course.save(update_fields=("default_fee", "updated_at"))
        self.enrollment.refresh_from_db()
        self.account.refresh_from_db()
        self.assertEqual(self.enrollment.agreed_fee, Decimal("1000.00"))
        self.assertEqual(self.account.agreed_fee, Decimal("1000.00"))
        self.assertEqual(self.account.final_fee, Decimal("900.00"))

    def test_fee_account_database_constraints_reject_invalid_money(self):
        cases = (
            {"agreed_fee": Decimal("-1.00"), "final_fee": Decimal("-101.00")},
            {"discount_amount": Decimal("1001.00"), "final_fee": Decimal("-1.00")},
            {"final_fee": Decimal("1.00")},
        )
        for values in cases:
            with self.subTest(values=values):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        FeeAccount.objects.filter(pk=self.account.pk).update(**values)

    def test_installment_constraints_reject_nonpositive_and_duplicate_rows(self):
        FeeInstallment.objects.create(
            fee_account=self.account,
            installment_number=1,
            due_date=self.today,
            amount=Decimal("900.00"),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FeeInstallment.objects.create(
                    fee_account=self.account,
                    installment_number=1,
                    due_date=self.today + timedelta(days=1),
                    amount=Decimal("900.00"),
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FeeInstallment.objects.create(
                    fee_account=self.other_account,
                    installment_number=1,
                    due_date=self.today,
                    amount=Decimal("0.00"),
                )

    def test_payment_database_constraints_reject_invalid_amount_and_void_state(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.direct_payment(amount="0.00", receipt="RCP-2026-ZERO0001")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Payment.objects.create(
                    fee_account=self.account,
                    receipt_number="RCP-2026-VOID0001",
                    payment_date=self.today,
                    amount=Decimal("10.00"),
                    payment_mode=Payment.Mode.CASH,
                    received_by=self.superuser,
                    status=Payment.Status.VOID,
                )

    def test_electronic_payment_requires_reference_in_model_and_database(self):
        payment = Payment(
            fee_account=self.account,
            payment_date=self.today,
            amount=Decimal("10.00"),
            payment_mode=Payment.Mode.UPI,
            received_by=self.superuser,
        )
        with self.assertRaises(ValidationError):
            payment.full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                payment.receipt_number = "RCP-2026-NOREF001"
                payment.save(force_insert=True)

    def test_issued_payment_is_immutable_and_cannot_be_deleted(self):
        payment = self.direct_payment()
        payment.amount = Decimal("101.00")
        with self.assertRaises(FinancialRecordImmutableError):
            payment.save()
        with self.assertRaises(FinancialRecordImmutableError):
            Payment.objects.filter(pk=payment.pk).update(notes="rewritten")
        with self.assertRaises(FinancialRecordImmutableError):
            Payment.objects.filter(pk=payment.pk).delete()
        with self.assertRaises(FinancialRecordImmutableError):
            payment.delete()

    def test_payment_protects_receiving_user_from_deletion(self):
        actor = User.objects.create_user(username="collector")
        self.direct_payment(actor=actor)
        with self.assertRaises(ProtectedError):
            actor.delete()

    @patch(
        "fees.models.generate_receipt_number",
        side_effect=("RCP-2026-DUPL0001", "RCP-2026-UNIQ0001"),
    )
    def test_receipt_collision_is_retried(self, generator):
        self.direct_payment(receipt="RCP-2026-DUPL0001")
        payment = Payment.objects.create(
            fee_account=self.account,
            payment_date=self.today,
            amount=Decimal("25.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.superuser,
        )
        self.assertEqual(payment.receipt_number, "RCP-2026-UNIQ0001")
        self.assertEqual(generator.call_count, 2)

    def test_totals_use_only_active_payments_and_are_not_stored(self):
        self.direct_payment(amount="300.00", receipt="RCP-2026-ACTIVE01")
        self.direct_payment(
            amount="200.00",
            receipt="RCP-2026-VOID0002",
            status=Payment.Status.VOID,
        )
        account = FeeAccount.objects.with_totals().get(pk=self.account.pk)
        self.assertEqual(account.paid_total, Decimal("300.00"))
        self.assertEqual(account.balance, Decimal("600.00"))
        self.assertEqual(account.get_fee_status(), "PARTIALLY_PAID")
        self.assertNotIn("paid_total", [field.name for field in FeeAccount._meta.fields])
        self.assertNotIn("balance", [field.name for field in FeeAccount._meta.fields])

    def test_zero_fee_account_is_paid_without_a_payment(self):
        enrollment = self.create_enrollment(code_suffix="3", final_fee="0.00")
        account = FeeAccount.objects.create(
            enrollment=enrollment,
            agreed_fee=Decimal("0.00"),
            discount_amount=Decimal("0.00"),
            final_fee=Decimal("0.00"),
        )
        annotated = FeeAccount.objects.with_totals().get(pk=account.pk)
        self.assertEqual(annotated.get_fee_status(), "PAID")
        self.assertEqual(annotated.balance, Decimal("0.00"))


class FeeServiceTests(FeeFixtureMixin, TestCase):
    def test_create_fee_account_copies_enrollment_and_is_idempotent(self):
        enrollment = self.create_enrollment(code_suffix="4", final_fee="550.00")
        first = create_fee_account(enrollment, actor=self.superuser)
        second = create_fee_account(enrollment, actor=self.superuser)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.final_fee, Decimal("550.00"))
        self.assertEqual(
            AuditLog.objects.filter(
                action="FEE_ACCOUNT_CREATE",
                object_id=str(first.pk),
            ).count(),
            1,
        )

    def test_pre_receipt_enrollment_fee_correction_syncs_and_is_audited(self):
        self.enrollment.agreed_fee = Decimal("1100.00")
        self.enrollment.discount_amount = Decimal("50.00")
        self.enrollment.save(
            update_fields=("agreed_fee", "discount_amount", "final_fee", "updated_at")
        )
        account = sync_fee_account_from_enrollment(
            self.enrollment,
            actor=self.superuser,
        )
        self.assertEqual(account.agreed_fee, Decimal("1100.00"))
        self.assertEqual(account.discount_amount, Decimal("50.00"))
        self.assertEqual(account.final_fee, Decimal("1050.00"))
        self.assertTrue(
            AuditLog.objects.filter(
                action="FEE_TERMS_UPDATE",
                object_id=str(account.pk),
            ).exists()
        )

    def test_enrollment_fee_change_is_rejected_after_plan_or_any_receipt(self):
        FeeInstallment.objects.create(
            fee_account=self.account,
            installment_number=1,
            due_date=self.today,
            amount=Decimal("900.00"),
        )
        with self.assertRaises(ValidationError):
            validate_enrollment_fee_terms_change(
                self.enrollment,
                agreed_fee=Decimal("1100.00"),
                discount_amount=Decimal("100.00"),
            )
        self.account.installments.all().delete()
        self.direct_payment(status=Payment.Status.VOID)
        with self.assertRaises(ValidationError):
            validate_enrollment_fee_terms_change(
                self.enrollment,
                agreed_fee=Decimal("1100.00"),
                discount_amount=Decimal("100.00"),
            )

    def test_record_payment_handles_partial_exact_and_overpayment(self):
        first = record_payment(
            self.account,
            amount=Decimal("400.00"),
            payment_date=self.today,
            payment_mode=Payment.Mode.CASH,
            actor=self.superuser,
        )
        self.assertTrue(first.receipt_number.startswith(f"RCP-{self.today.year}-"))
        self.assertEqual(self.account.get_paid_total(), Decimal("400.00"))
        with self.assertRaises(ValidationError):
            record_payment(
                self.account,
                amount=Decimal("500.01"),
                payment_date=self.today,
                payment_mode=Payment.Mode.CASH,
                actor=self.superuser,
            )
        record_payment(
            self.account,
            amount=Decimal("500.00"),
            payment_date=self.today,
            payment_mode=Payment.Mode.CASH,
            actor=self.superuser,
        )
        self.assertEqual(self.account.get_balance(), Decimal("0.00"))
        with self.assertRaises(ValidationError):
            record_payment(
                self.account,
                amount=Decimal("0.01"),
                payment_date=self.today,
                payment_mode=Payment.Mode.CASH,
                actor=self.superuser,
            )

    def test_record_payment_rejects_nonpositive_future_and_missing_reference(self):
        for amount in (Decimal("0.00"), Decimal("-1.00")):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                record_payment(
                    self.account,
                    amount=amount,
                    payment_date=self.today,
                    payment_mode=Payment.Mode.CASH,
                    actor=self.superuser,
                )
        with self.assertRaises(ValidationError):
            record_payment(
                self.account,
                amount=Decimal("1.00"),
                payment_date=self.today + timedelta(days=1),
                payment_mode=Payment.Mode.CASH,
                actor=self.superuser,
            )
        with self.assertRaises(ValidationError):
            record_payment(
                self.account,
                amount=Decimal("1.00"),
                payment_date=self.today,
                payment_mode=Payment.Mode.UPI,
                actor=self.superuser,
            )

    def test_payment_and_audit_commit_together_and_mask_sensitive_fields(self):
        payment = record_payment(
            self.account,
            amount=Decimal("100.00"),
            payment_date=self.today,
            payment_mode=Payment.Mode.UPI,
            reference_number="BANK-SECRET-123",
            notes="private reconciliation note",
            actor=self.superuser,
        )
        event = AuditLog.objects.get(action="PAYMENT_CREATE", object_id=str(payment.pk))
        self.assertNotIn("reference_number", event.after_data)
        self.assertNotIn("notes", event.after_data)
        self.assertEqual(event.after_data["paid_total"], "100.00")
        self.assertEqual(event.after_data["balance"], "800.00")

        with patch("fees.services.log_event", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                record_payment(
                    self.account,
                    amount=Decimal("25.00"),
                    payment_date=self.today,
                    payment_mode=Payment.Mode.CASH,
                    actor=self.superuser,
                )
        self.assertEqual(
            Payment.objects.filter(fee_account=self.account).count(),
            1,
        )

    def test_record_payment_requires_permission_and_branch_scope(self):
        other_actor = self.branch_user(
            "north-accountant",
            self.other_branch,
            "add_payment",
            "view_feeaccount",
        )
        with self.assertRaises(PermissionDenied):
            record_payment(
                self.account,
                amount=Decimal("10.00"),
                payment_date=self.today,
                payment_mode=Payment.Mode.CASH,
                actor=other_actor,
            )
        no_permission = self.branch_user("main-viewer", self.branch, "view_feeaccount")
        with self.assertRaises(PermissionDenied):
            record_payment(
                self.account,
                amount=Decimal("10.00"),
                payment_date=self.today,
                payment_mode=Payment.Mode.CASH,
                actor=no_permission,
            )

    def test_void_is_audited_idempotent_and_restores_balance(self):
        payment = record_payment(
            self.account,
            amount=Decimal("250.00"),
            payment_date=self.today,
            payment_mode=Payment.Mode.CASH,
            actor=self.superuser,
        )
        first = void_payment(payment, actor=self.superuser, reason="Wrong account")
        self.assertTrue(first.changed)
        first.payment.refresh_from_db()
        self.assertEqual(first.payment.status, Payment.Status.VOID)
        self.assertEqual(first.payment.void_reason, "Wrong account")
        self.assertEqual(self.account.get_paid_total(), Decimal("0.00"))
        self.assertEqual(
            AuditLog.objects.filter(action="PAYMENT_VOID", object_id=str(payment.pk)).count(),
            1,
        )
        second = void_payment(payment.pk, actor=self.superuser, reason="Repeated request")
        self.assertFalse(second.changed)
        self.assertEqual(
            AuditLog.objects.filter(action="PAYMENT_VOID", object_id=str(payment.pk)).count(),
            1,
        )
        with self.assertRaises(FinancialRecordImmutableError):
            second.payment.status = Payment.Status.ACTIVE
            second.payment.save()

    def test_void_requires_reason_permission_and_scope(self):
        payment = self.direct_payment()
        with self.assertRaises(ValidationError):
            void_payment(payment, actor=self.superuser, reason="   ")
        user = self.branch_user("collector-only", self.branch, "view_payment")
        with self.assertRaises(PermissionDenied):
            void_payment(payment, actor=user, reason="Correction")
        north = self.branch_user(
            "north-manager",
            self.other_branch,
            "view_payment",
            "void_payment",
        )
        with self.assertRaises(PermissionDenied):
            void_payment(payment, actor=north, reason="Correction")

    def test_replace_installment_plan_is_atomic_validated_and_audited(self):
        plan = replace_installment_plan(
            self.account,
            (
                {
                    "title": "Admission",
                    "due_date": self.today,
                    "amount": Decimal("400.00"),
                },
                {
                    "title": "Completion",
                    "due_date": self.today + timedelta(days=30),
                    "amount": Decimal("500.00"),
                },
            ),
            actor=self.superuser,
        )
        self.assertEqual([row.installment_number for row in plan], [1, 2])
        self.assertEqual(self.account.installments.count(), 2)
        self.assertEqual(
            AuditLog.objects.filter(
                action="INSTALLMENT_PLAN_REPLACE",
                object_id=str(self.account.pk),
            ).count(),
            1,
        )
        with self.assertRaises(ValidationError):
            replace_installment_plan(
                self.account,
                ({"due_date": self.today, "amount": Decimal("899.99")},),
                actor=self.superuser,
            )
        self.assertEqual(self.account.installments.count(), 2)
        with self.assertRaises(ValidationError):
            replace_installment_plan(
                self.account,
                (
                    {
                        "due_date": self.today + timedelta(days=2),
                        "amount": Decimal("400.00"),
                    },
                    {
                        "due_date": self.today + timedelta(days=1),
                        "amount": Decimal("500.00"),
                    },
                ),
                actor=self.superuser,
            )

    def test_empty_plan_is_allowed_but_any_receipt_freezes_plan(self):
        replace_installment_plan(self.account, (), actor=self.superuser)
        self.assertFalse(self.account.installments.exists())
        self.direct_payment(status=Payment.Status.VOID)
        with self.assertRaises(ValidationError):
            replace_installment_plan(
                self.account,
                ({"due_date": self.today, "amount": Decimal("900.00")},),
                actor=self.superuser,
            )


class InstallmentStatusTests(FeeFixtureMixin, TestCase):
    def setUp(self):
        FeeInstallment.objects.bulk_create(
            (
                FeeInstallment(
                    fee_account=self.account,
                    installment_number=1,
                    due_date=self.today - timedelta(days=1),
                    amount=Decimal("300.00"),
                ),
                FeeInstallment(
                    fee_account=self.account,
                    installment_number=2,
                    due_date=self.today,
                    amount=Decimal("300.00"),
                ),
                FeeInstallment(
                    fee_account=self.account,
                    installment_number=3,
                    due_date=self.today + timedelta(days=3),
                    amount=Decimal("300.00"),
                ),
            )
        )

    def test_fifo_states_distinguish_collection_and_timing(self):
        self.direct_payment(amount="450.00")
        states = installment_states(self.account, on_date=self.today)
        self.assertEqual(states[0].collection_state, CollectionState.PAID)
        self.assertEqual(states[0].due_state, DueState.SETTLED)
        self.assertEqual(states[1].collection_state, CollectionState.PARTIALLY_PAID)
        self.assertEqual(states[1].allocated_amount, Decimal("150.00"))
        self.assertEqual(states[1].due_state, DueState.DUE_TODAY)
        self.assertEqual(states[2].collection_state, CollectionState.UNPAID)
        self.assertEqual(states[2].due_state, DueState.DUE_SOON)
        summary = account_due_summary(self.account, on_date=self.today)
        self.assertEqual(summary.state, DueState.DUE_TODAY)
        self.assertTrue(summary.due_today)
        self.assertTrue(summary.due_soon)
        self.assertFalse(summary.overdue)

    def test_overdue_has_display_priority_and_due_filters_can_overlap(self):
        self.direct_payment(amount="100.00")
        summary = account_due_summary(self.account, on_date=self.today)
        self.assertEqual(summary.state, DueState.OVERDUE)
        self.assertTrue(summary.overdue)
        self.assertTrue(summary.due_today)
        self.assertTrue(summary.due_soon)
        queryset = FeeAccount.objects.all()
        for state in (DueState.OVERDUE, DueState.DUE_TODAY, DueState.DUE_SOON):
            with self.subTest(state=state):
                self.assertTrue(
                    filter_fee_accounts_by_due_state(
                        queryset,
                        state,
                        on_date=self.today,
                    ).filter(pk=self.account.pk).exists()
                )

    def test_fully_paid_plan_is_settled(self):
        self.direct_payment(amount="900.00")
        summary = account_due_summary(self.account, on_date=self.today)
        self.assertEqual(summary.state, DueState.SETTLED)
        self.assertTrue(
            all(item.due_state == DueState.SETTLED for item in summary.installments)
        )

    def test_account_without_plan_has_no_due_classification(self):
        summary = account_due_summary(self.other_account, on_date=self.today)
        self.assertEqual(summary.state, DueState.NO_PLAN)


class FeeAccessAndViewTests(FeeFixtureMixin, TestCase):
    def setUp(self):
        self.accountant = self.branch_user(
            "main-accountant",
            self.branch,
            "view_feeaccount",
            "view_feeinstallment",
            "view_payment",
            "add_payment",
            "view_fee_reports",
        )

    def test_scopes_accounts_and_payments_to_linked_staff_branch(self):
        own_payment = self.direct_payment(receipt="RCP-2026-MAIN0001")
        other_payment = self.direct_payment(
            self.other_account,
            receipt="RCP-2026-NORTH001",
        )
        accounts = scope_fee_account_queryset(FeeAccount.objects.all(), self.accountant)
        payments = scope_payment_queryset(Payment.objects.all(), self.accountant)
        self.assertQuerySetEqual(accounts, [self.account], ordered=False)
        self.assertQuerySetEqual(payments, [own_payment], ordered=False)
        self.assertNotIn(other_payment, payments)

    def test_unlinked_operational_user_has_empty_scope(self):
        user = User.objects.create_user(username="unlinked")
        user.groups.add(Group.objects.get_or_create(name="Accountant")[0])
        self.grant_permissions(user, "view_feeaccount")
        self.assertFalse(
            scope_fee_account_queryset(FeeAccount.objects.all(), user).exists()
        )

    def test_anonymous_redirects_and_authenticated_missing_permission_gets_403(self):
        url = reverse("fees:account_list")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        no_access = User.objects.create_user(username="no-fees")
        self.client.force_login(no_access)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

    def test_account_list_and_detail_hide_other_branch(self):
        self.client.force_login(self.accountant)
        response = self.client.get(reverse("fees:account_list"))
        self.assertContains(response, self.enrollment.enrollment_code)
        self.assertNotContains(response, self.other_enrollment.enrollment_code)
        response = self.client.get(
            reverse("fees:account_detail", args=(self.other_account.pk,))
        )
        self.assertEqual(response.status_code, 404)

    def test_collect_payment_view_records_server_side_actor_and_receipt(self):
        self.client.force_login(self.accountant)
        response = self.client.post(
            reverse("fees:payment_create", args=(self.account.pk,)),
            {
                "amount": "200.00",
                "payment_date": self.today.isoformat(),
                "payment_mode": Payment.Mode.UPI,
                "reference_number": "UPI-123",
                "notes": "First installment",
                "received_by": self.superuser.pk,
            },
        )
        payment = Payment.objects.get(fee_account=self.account)
        self.assertRedirects(response, reverse("fees:payment_receipt", args=(payment.pk,)))
        self.assertEqual(payment.received_by, self.accountant)
        self.assertEqual(payment.amount, Decimal("200.00"))

    def test_collect_payment_tampering_other_branch_returns_404(self):
        self.client.force_login(self.accountant)
        response = self.client.post(
            reverse("fees:payment_create", args=(self.other_account.pk,)),
            {
                "amount": "10.00",
                "payment_date": self.today.isoformat(),
                "payment_mode": Payment.Mode.CASH,
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(Payment.objects.filter(fee_account=self.other_account).exists())

    def test_payment_form_rejects_future_electronic_and_overpayment(self):
        form = PaymentForm(
            {
                "amount": "900.01",
                "payment_date": (self.today + timedelta(days=1)).isoformat(),
                "payment_mode": Payment.Mode.CARD,
                "reference_number": "",
                "notes": "",
            },
            fee_account=self.account,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("amount", form.errors)
        self.assertIn("payment_date", form.errors)
        self.assertIn("reference_number", form.errors)

    def test_void_view_requires_custom_permission_and_is_posted_with_audit(self):
        payment = self.direct_payment()
        self.client.force_login(self.accountant)
        response = self.client.get(reverse("fees:payment_void", args=(payment.pk,)))
        self.assertEqual(response.status_code, 403)

        self.grant_permissions(self.accountant, "void_payment")
        response = self.client.post(
            reverse("fees:payment_void", args=(payment.pk,)),
            {"reason": "Entered for wrong student"},
        )
        self.assertRedirects(
            response,
            reverse("fees:payment_receipt", args=(payment.pk,)),
        )
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.VOID)
        self.assertTrue(
            AuditLog.objects.filter(action="PAYMENT_VOID", object_id=str(payment.pk)).exists()
        )
        receipt = self.client.get(reverse("fees:payment_receipt", args=(payment.pk,)))
        self.assertContains(receipt, "VOID")
        self.assertContains(receipt, "Entered for wrong student")

    def test_installment_plan_view_saves_full_plan_and_freezes_after_receipt(self):
        self.grant_permissions(
            self.accountant,
            "add_feeinstallment",
            "change_feeinstallment",
        )
        self.client.force_login(self.accountant)
        url = reverse("fees:installment_plan", args=(self.account.pk,))
        response = self.client.post(
            url,
            {
                "installments-TOTAL_FORMS": "3",
                "installments-INITIAL_FORMS": "0",
                "installments-MIN_NUM_FORMS": "0",
                "installments-MAX_NUM_FORMS": "24",
                "installments-0-title": "First",
                "installments-0-due_date": self.today.isoformat(),
                "installments-0-amount": "400.00",
                "installments-0-notes": "",
                "installments-1-title": "Second",
                "installments-1-due_date": (self.today + timedelta(days=30)).isoformat(),
                "installments-1-amount": "500.00",
                "installments-1-notes": "",
                "installments-2-title": "",
                "installments-2-due_date": "",
                "installments-2-amount": "",
                "installments-2-notes": "",
            },
        )
        self.assertRedirects(response, reverse("fees:account_detail", args=(self.account.pk,)))
        self.assertEqual(self.account.installments.count(), 2)
        self.direct_payment(receipt="RCP-2026-FREEZE01")
        response = self.client.get(url)
        self.assertContains(response, "plan is frozen")

    def test_paid_partial_and_due_filters(self):
        FeeInstallment.objects.create(
            fee_account=self.account,
            installment_number=1,
            due_date=self.today - timedelta(days=1),
            amount=Decimal("900.00"),
        )
        self.direct_payment(amount="100.00")
        self.client.force_login(self.accountant)
        response = self.client.get(
            reverse("fees:account_list"),
            {"status": "PARTIALLY_PAID", "due": "OVERDUE"},
        )
        self.assertContains(response, self.enrollment.enrollment_code)
        self.assertNotContains(response, self.other_enrollment.enrollment_code)

    def test_payment_history_and_report_are_scoped_and_exclude_void_totals(self):
        active = self.direct_payment(amount="150.00", receipt="RCP-2026-REPORT01")
        self.direct_payment(
            amount="75.00",
            receipt="RCP-2026-REPORT02",
            status=Payment.Status.VOID,
        )
        self.direct_payment(
            self.other_account,
            amount="300.00",
            receipt="RCP-2026-REPORT03",
        )
        self.client.force_login(self.accountant)
        history = self.client.get(reverse("fees:payment_list"))
        self.assertContains(history, active.receipt_number)
        self.assertContains(history, "RCP-2026-REPORT02")
        self.assertNotContains(history, "RCP-2026-REPORT03")
        report = self.client.get(
            reverse("fees:collection_report"),
            {"date_from": self.today.isoformat(), "date_to": self.today.isoformat()},
        )
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.context["total"], Decimal("150.00"))
        self.assertEqual(report.context["payment_count"], 1)
        self.assertContains(report, active.receipt_number)
        self.assertNotContains(report, "RCP-2026-REPORT02")
        self.assertNotContains(report, "RCP-2026-REPORT03")

    def test_trainer_has_no_fee_access_without_explicit_permission(self):
        trainer = self.branch_user("trainer", self.branch, group="Trainer")
        self.client.force_login(trainer)
        response = self.client.get(reverse("fees:account_detail", args=(self.account.pk,)))
        self.assertEqual(response.status_code, 403)

    def test_no_payment_edit_or_delete_routes_exist(self):
        for route_name in ("payment_update", "payment_delete"):
            with self.subTest(route=route_name), self.assertRaises(NoReverseMatch):
                reverse(f"fees:{route_name}", args=(1,))


class InstallmentFormSetTests(FeeFixtureMixin, TestCase):
    def test_formset_rejects_wrong_total_and_out_of_order_dates(self):
        data = {
            "installments-TOTAL_FORMS": "2",
            "installments-INITIAL_FORMS": "0",
            "installments-MIN_NUM_FORMS": "0",
            "installments-MAX_NUM_FORMS": "24",
            "installments-0-title": "Later",
            "installments-0-due_date": (self.today + timedelta(days=2)).isoformat(),
            "installments-0-amount": "400.00",
            "installments-0-notes": "",
            "installments-1-title": "Earlier",
            "installments-1-due_date": (self.today + timedelta(days=1)).isoformat(),
            "installments-1-amount": "400.00",
            "installments-1-notes": "",
        }
        formset = InstallmentPlanFormSet(
            data,
            prefix="installments",
            fee_account=self.account,
        )
        self.assertFalse(formset.is_valid())
        errors = " ".join(formset.non_form_errors())
        self.assertIn("chronological", errors)


@skipUnlessDBFeature("has_select_for_update")
class PaymentConcurrencyTests(FeeFixtureMixin, TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.today = timezone.localdate()
        self.branch = Branch.objects.create(
            branch_code="RACE",
            branch_name="Race Branch",
        )
        self.category = StudentCategory.objects.create(name="Race Category")
        self.course = Course.objects.create(
            course_code="RACE-COURSE",
            name="Concurrency Course",
            default_fee=Decimal("900.00"),
        )
        self.student = Student.objects.create(
            first_name="Concurrent",
            phone="9876500000",
            category=self.category,
            branch=self.branch,
        )
        self.enrollment = Enrollment.objects.create(
            student=self.student,
            course=self.course,
            branch=self.branch,
            agreed_fee=Decimal("900.00"),
            discount_amount=Decimal("0.00"),
        )
        self.account = FeeAccount.objects.create(
            enrollment=self.enrollment,
            agreed_fee=Decimal("900.00"),
            discount_amount=Decimal("0.00"),
            final_fee=Decimal("900.00"),
        )
        self.superuser = User.objects.create_superuser(
            username="race-root",
            password="safe-pass-123",
        )

    def test_competing_payments_cannot_collect_more_than_balance(self):
        barrier = threading.Barrier(2)
        results = []
        result_lock = threading.Lock()

        def worker():
            close_old_connections()
            actor = User.objects.get(pk=self.superuser.pk)
            barrier.wait()
            try:
                record_payment(
                    self.account.pk,
                    amount=Decimal("600.00"),
                    payment_date=self.today,
                    payment_mode=Payment.Mode.CASH,
                    actor=actor,
                )
            except ValidationError:
                outcome = "rejected"
            else:
                outcome = "recorded"
            finally:
                close_old_connections()
            with result_lock:
                results.append(outcome)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertEqual(sorted(results), ["recorded", "rejected"])
        account = FeeAccount.objects.with_totals().get(pk=self.account.pk)
        self.assertEqual(account.paid_total, Decimal("600.00"))
        self.assertGreaterEqual(account.balance, Decimal("0.00"))
