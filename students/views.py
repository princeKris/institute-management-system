from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from academics.models import Course
from audit.services import log_event, model_snapshot
from core.models import Branch
from core.pagination import paginate_collection
from enrollments.models import StudentSchedule
from fees.models import FeeAccount
from staff.access import get_staff_branch_scope
from staff.models import Staff

from .access import (
    branches_for_user,
    get_student_access_scope,
    scope_student_queryset,
)
from .forms import StudentCategoryForm, StudentForm
from .models import Student, StudentCategory


class ProtectedPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Redirect anonymous users and return 403 to authenticated non-members."""


class StudentListView(ProtectedPermissionMixin, ListView):
    model = Student
    permission_required = "students.view_student"
    template_name = "students/student_list.html"
    context_object_name = "students"
    paginate_by = 20
    COHORTS = (
        ("active", "Active records"),
        ("completed", "Completed records"),
        ("inactive", "Inactive / archived"),
        ("all", "All records"),
    )
    COHORT_STATUSES = {
        "active": (Student.Status.ACTIVE,),
        "completed": (Student.Status.COMPLETED,),
        "inactive": (Student.Status.INACTIVE, Student.Status.ARCHIVED),
        "all": (),
    }

    def get_queryset(self):
        queryset = scope_student_queryset(
            Student.objects.select_related("category", "branch"),
            self.request.user,
        )
        query = self.request.GET.get("q", "").strip()[:100]
        category = self.request.GET.get("category", "").strip()
        branch = self.request.GET.get("branch", "").strip()
        status = self.request.GET.get("status", "").strip()
        self.cohort = self.request.GET.get("cohort", "").strip().lower()
        course = self.request.GET.get("course", "").strip()
        trainer = self.request.GET.get("trainer", "").strip()
        schedule_day = self.request.GET.get("schedule_day", "").strip()
        fee_status = self.request.GET.get("fee_status", "").strip()

        # Applying each word separately supports natural searches such as
        # "Anita Rao" while retaining indexed exact code/phone lookups.
        for term in query.split():
            queryset = queryset.filter(
                Q(student_code__icontains=term)
                | Q(reference_number__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
                | Q(phone__icontains=term)
                | Q(alternate_phone__icontains=term)
                | Q(email__icontains=term)
            )
        if category.isdigit():
            queryset = queryset.filter(category_id=category)
        if branch.isdigit():
            queryset = queryset.filter(branch_id=branch)
        if status in Student.Status.values:
            queryset = queryset.filter(status=status)
            self.cohort = {
                Student.Status.ACTIVE: "active",
                Student.Status.COMPLETED: "completed",
                Student.Status.INACTIVE: "inactive",
                Student.Status.ARCHIVED: "inactive",
            }[status]
        else:
            status = ""
            if self.cohort not in self.COHORT_STATUSES:
                self.cohort = "active"
            statuses = self.COHORT_STATUSES[self.cohort]
            if statuses:
                queryset = queryset.filter(status__in=statuses)
        if self.request.user.has_perm("enrollments.view_enrollment"):
            if course.isdigit():
                queryset = queryset.filter(enrollments__course_id=course)
            if trainer.isdigit():
                queryset = queryset.filter(enrollments__primary_trainer_id=trainer)
            if schedule_day.isdigit() and int(schedule_day) in StudentSchedule.Weekday.values:
                queryset = queryset.filter(
                    enrollments__schedules__day_of_week=int(schedule_day),
                    enrollments__schedules__is_active=True,
                )
        if self.request.user.has_perm("fees.view_feeaccount") and fee_status:
            accounts = FeeAccount.objects.all()
            account_ids = {
                "PAID": accounts.paid,
                "PARTIAL": accounts.partially_paid,
                "UNPAID": accounts.unpaid,
                "OUTSTANDING": accounts.outstanding,
            }
            if fee_status in account_ids:
                queryset = queryset.filter(
                    enrollments__id__in=account_ids[fee_status]().values(
                        "enrollment_id"
                    )
                )
        return queryset.distinct()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        staff_scope = get_staff_branch_scope(self.request.user)
        trainers = staff_scope.apply_to_staff(
            Staff.objects.filter(status=Staff.Status.ACTIVE)
        ).order_by("first_name", "last_name")
        context.update(
            {
                "categories": StudentCategory.objects.order_by("name"),
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "status_choices": Student.Status.choices,
                "courses": Course.objects.order_by("name"),
                "trainers": trainers,
                "schedule_days": StudentSchedule.Weekday.choices,
                "fee_status_choices": (
                    ("PAID", "Paid"),
                    ("PARTIAL", "Partially paid"),
                    ("UNPAID", "Unpaid"),
                    ("OUTSTANDING", "Any outstanding"),
                ),
                "selected_category": self.request.GET.get("category", ""),
                "selected_branch": self.request.GET.get("branch", ""),
                "selected_status": self.request.GET.get("status", ""),
                "selected_course": self.request.GET.get("course", ""),
                "selected_trainer": self.request.GET.get("trainer", ""),
                "selected_schedule_day": self.request.GET.get("schedule_day", ""),
                "selected_fee_status": self.request.GET.get("fee_status", ""),
                "query": self.request.GET.get("q", "").strip(),
            }
        )
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        cohort_base = self.request.GET.copy()
        for parameter in ("page", "cohort", "status"):
            cohort_base.pop(parameter, None)
        cohort_tabs = []
        for value, label in self.COHORTS:
            parameters = cohort_base.copy()
            parameters["cohort"] = value
            cohort_tabs.append(
                {"value": value, "label": label, "query": parameters.urlencode()}
            )
        context["query_string"] = query_params.urlencode()
        context["cohort"] = self.cohort
        context["cohort_tabs"] = cohort_tabs
        return context


class StudentCreateView(ProtectedPermissionMixin, CreateView):
    model = Student
    form_class = StudentForm
    permission_required = "students.add_student"
    template_name = "students/student_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        scope = get_student_access_scope(self.request.user)
        if scope.branch_id is not None:
            initial["branch"] = scope.branch_id
        elif scope.is_global:
            linked_staff = getattr(self.request.user, "staff_profile", None)
            if linked_staff and linked_staff.branch.is_active:
                initial["branch"] = linked_staff.branch
            active_branches = Branch.objects.filter(is_active=True)
            if "branch" not in initial and active_branches.count() == 1:
                initial["branch"] = active_branches.first()
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        log_event(
            action="STUDENT_CREATE",
            obj=self.object,
            user=self.request.user,
            description=f"Created student {self.object.student_code}.",
            after_data=self.object,
        )
        messages.success(
            self.request,
            f"Student {self.object.full_name} was created with code "
            f"{self.object.student_code}.",
        )
        return response


class StudentDetailView(ProtectedPermissionMixin, DetailView):
    model = Student
    permission_required = "students.view_student"
    template_name = "students/student_detail.html"
    context_object_name = "student"

    def get_queryset(self):
        return scope_student_queryset(
            Student.objects.select_related("category", "branch"),
            self.request.user,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.has_perm("enrollments.view_enrollment"):
            from enrollments.models import Enrollment

            enrollment_queryset = self.object.enrollments.select_related(
                "course", "primary_trainer"
            ).prefetch_related(
                Prefetch(
                    "schedules",
                    queryset=StudentSchedule.objects.filter(is_active=True).order_by(
                        "day_of_week", "start_time"
                    ),
                )
            ).order_by("-join_date", "-id")
            ongoing_page, ongoing_query = paginate_collection(
                self.request,
                enrollment_queryset.filter(
                    status__in=(Enrollment.Status.ACTIVE, Enrollment.Status.ON_HOLD)
                ),
                per_page=8,
                parameter="ongoing_page",
            )
            completed_page, completed_query = paginate_collection(
                self.request,
                enrollment_queryset.filter(status=Enrollment.Status.COMPLETED),
                per_page=8,
                parameter="completed_page",
            )
            closed_page, closed_query = paginate_collection(
                self.request,
                enrollment_queryset.filter(
                    status__in=(
                        Enrollment.Status.DISCONTINUED,
                        Enrollment.Status.CANCELLED,
                    )
                ),
                per_page=8,
                parameter="closed_page",
            )
            enrollments = [
                *list(ongoing_page.object_list),
                *list(completed_page.object_list),
                *list(closed_page.object_list),
            ]
            if self.request.user.has_perm(
                "progress.view_enrollmenttopicprogress"
            ):
                from progress.services import progress_summaries

                summary_map = progress_summaries(enrollments)
                for enrollment in enrollments:
                    enrollment.progress_snapshot = summary_map[enrollment.pk]
            if self.request.user.has_perm("fees.view_feeaccount"):
                account_map = {
                    account.enrollment_id: account
                    for account in FeeAccount.objects.with_totals().filter(
                        enrollment__in=enrollments
                    )
                }
                for enrollment in enrollments:
                    enrollment.fee_summary = account_map.get(enrollment.pk)
            context.update(
                {
                    "enrollments": enrollments,
                    "ongoing_enrollments": ongoing_page,
                    "ongoing_query": ongoing_query,
                    "completed_enrollments": completed_page,
                    "completed_query": completed_query,
                    "closed_enrollments": closed_page,
                    "closed_query": closed_query,
                }
            )
        if self.request.user.has_perm("attendance.view_attendancerecord"):
            from attendance.models import AttendanceRecord

            context["recent_attendance"] = (
                AttendanceRecord.objects.filter(enrollment__student=self.object)
                .select_related("enrollment__course")
                .prefetch_related("segments")
                .order_by("-date", "-id")[:10]
            )
        return context


class StudentUpdateView(ProtectedPermissionMixin, UpdateView):
    model = Student
    form_class = StudentForm
    permission_required = "students.change_student"
    template_name = "students/student_form.html"

    def get_queryset(self):
        return scope_student_queryset(
            Student.objects.select_related("category", "branch"),
            self.request.user,
        )

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        before = model_snapshot(Student.objects.get(pk=self.object.pk))
        response = super().form_valid(form)
        log_event(
            action="STUDENT_UPDATE",
            obj=self.object,
            user=self.request.user,
            description=f"Updated student {self.object.student_code}.",
            before_data=before,
            after_data=self.object,
        )
        messages.success(self.request, "Student details were updated.")
        return response


class StudentToggleStatusView(ProtectedPermissionMixin, View):
    permission_required = "students.change_student"
    http_method_names = ["post"]

    def post(self, request, pk):
        student = get_object_or_404(
            scope_student_queryset(Student.objects.all(), request.user),
            pk=pk,
        )
        before_status = student.status
        action = request.POST.get("action")
        if action == "deactivate":
            student.status = Student.Status.INACTIVE
            message = f"{student.full_name} was deactivated."
        elif action == "reactivate":
            student.status = Student.Status.ACTIVE
            message = f"{student.full_name} was reactivated."
        else:
            return HttpResponseBadRequest("Unknown status action.")

        student.save(update_fields=("status", "updated_at"))
        log_event(
            action="STUDENT_STATUS_CHANGE",
            obj=student,
            user=request.user,
            description=message,
            before_data={"status": before_status},
            after_data={"status": student.status},
        )
        messages.success(request, message)
        return redirect(student)


class CategoryListView(ProtectedPermissionMixin, ListView):
    model = StudentCategory
    permission_required = "students.view_studentcategory"
    template_name = "students/category_list.html"
    context_object_name = "categories"

    def get_queryset(self):
        scope = get_student_access_scope(self.request.user)
        if scope.is_global:
            count = Count("students")
        else:
            # A missing linked profile deliberately produces zero, never global totals.
            count = Count(
                "students",
                filter=Q(students__branch_id=scope.branch_id or 0),
            )
        return StudentCategory.objects.annotate(student_count=count)


class CategoryCreateView(ProtectedPermissionMixin, CreateView):
    model = StudentCategory
    form_class = StudentCategoryForm
    permission_required = "students.add_studentcategory"
    template_name = "students/category_form.html"
    success_url = reverse_lazy("students:category_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_event(
            action="STUDENT_CATEGORY_CREATE",
            obj=self.object,
            user=self.request.user,
            description=f"Created student category {self.object.name}.",
            after_data=self.object,
        )
        messages.success(self.request, "Student category was created.")
        return response


class CategoryUpdateView(ProtectedPermissionMixin, UpdateView):
    model = StudentCategory
    form_class = StudentCategoryForm
    permission_required = "students.change_studentcategory"
    template_name = "students/category_form.html"
    success_url = reverse_lazy("students:category_list")

    def form_valid(self, form):
        before = model_snapshot(StudentCategory.objects.get(pk=self.object.pk))
        response = super().form_valid(form)
        log_event(
            action="STUDENT_CATEGORY_UPDATE",
            obj=self.object,
            user=self.request.user,
            description=f"Updated student category {self.object.name}.",
            before_data=before,
            after_data=self.object,
        )
        messages.success(self.request, "Student category was updated.")
        return response


class CategoryToggleStatusView(ProtectedPermissionMixin, View):
    permission_required = "students.change_studentcategory"
    http_method_names = ["post"]

    def post(self, request, pk):
        category = get_object_or_404(StudentCategory, pk=pk)
        before_active = category.is_active
        action = request.POST.get("action")
        if action == "deactivate":
            category.is_active = False
            message = f"{category.name} was deactivated."
        elif action == "reactivate":
            category.is_active = True
            message = f"{category.name} was reactivated."
        else:
            return HttpResponseBadRequest("Unknown status action.")

        category.save(update_fields=("is_active", "updated_at"))
        log_event(
            action="STUDENT_CATEGORY_STATUS_CHANGE",
            obj=category,
            user=request.user,
            description=message,
            before_data={"is_active": before_active},
            after_data={"is_active": category.is_active},
        )
        messages.success(request, message)
        return redirect(reverse("students:category_list"))
