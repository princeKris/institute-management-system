from datetime import date

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View
from django.views.generic import (
    CreateView,
    DetailView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
)

from academics.models import Course
from core.models import Branch
from core.pagination import paginate_collection
from fees.services import create_fee_account, sync_fee_account_from_enrollment
from staff.models import Staff
from audit.services import log_event, model_snapshot

from .access import (
    branches_for_user,
    get_enrollment_access_scope,
    scope_enrollment_queryset,
)
from .forms import (
    EnrollmentForm,
    ApplyScheduleTemplateForm,
    ExpectedSessionsFilterForm,
    ScheduleExceptionForm,
    ScheduleTemplateForm,
    ScheduleTemplateRowForm,
    StudentScheduleForm,
)
from .models import (
    Enrollment,
    ScheduleException,
    ScheduleTemplate,
    ScheduleTemplateRow,
    StudentSchedule,
)
from .services import expected_sessions_for_date


class ProtectedPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Anonymous users are redirected; authenticated users without access get 403."""


def _enrollment_queryset_for(user):
    return scope_enrollment_queryset(
        Enrollment.objects.select_related(
            "student",
            "course",
            "branch",
            "primary_trainer",
        ),
        user=user,
    )


def _staff_queryset_for(user):
    queryset = Staff.objects.all()
    scope = get_enrollment_access_scope(user)
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(branch_id=scope.branch_id)


def _add_model_validation_errors(form, error):
    if hasattr(error, "message_dict"):
        for field_name, errors in error.message_dict.items():
            target = field_name if field_name in form.fields else None
            for message in errors:
                form.add_error(target, message)
    else:
        form.add_error(None, error)


class EnrollmentListView(ProtectedPermissionMixin, ListView):
    model = Enrollment
    permission_required = "enrollments.view_enrollment"
    template_name = "enrollments/enrollment_list.html"
    context_object_name = "enrollments"
    paginate_by = 20
    STATE_GROUPS = (
        ("ongoing", "Ongoing"),
        ("on-hold", "On hold"),
        ("completed", "Completed"),
        ("closed", "Closed"),
        ("all", "All"),
    )
    STATE_STATUSES = {
        "ongoing": (Enrollment.Status.ACTIVE,),
        "on-hold": (Enrollment.Status.ON_HOLD,),
        "completed": (Enrollment.Status.COMPLETED,),
        "closed": (
            Enrollment.Status.DISCONTINUED,
            Enrollment.Status.CANCELLED,
        ),
        "all": (),
    }

    def get_queryset(self):
        queryset = _enrollment_queryset_for(self.request.user)
        self.query = self.request.GET.get("q", "").strip()[:100]
        self.status_filter = self.request.GET.get("status", "").strip().upper()
        self.state_group = self.request.GET.get("state", "").strip().lower()
        self.branch_filter = self.request.GET.get("branch", "").strip()
        self.course_filter = self.request.GET.get("course", "").strip()
        self.trainer_filter = self.request.GET.get("trainer", "").strip()

        for term in self.query.split():
            queryset = queryset.filter(
                Q(enrollment_code__icontains=term)
                | Q(student__student_code__icontains=term)
                | Q(student__reference_number__icontains=term)
                | Q(student__first_name__icontains=term)
                | Q(student__last_name__icontains=term)
                | Q(student__phone__icontains=term)
                | Q(course__course_code__icontains=term)
                | Q(course__name__icontains=term)
            )
        if self.status_filter in Enrollment.Status.values:
            queryset = queryset.filter(status=self.status_filter)
            self.state_group = {
                Enrollment.Status.ACTIVE: "ongoing",
                Enrollment.Status.ON_HOLD: "on-hold",
                Enrollment.Status.COMPLETED: "completed",
                Enrollment.Status.DISCONTINUED: "closed",
                Enrollment.Status.CANCELLED: "closed",
            }[self.status_filter]
        else:
            self.status_filter = ""
            if self.state_group not in self.STATE_STATUSES:
                self.state_group = "ongoing"
            statuses = self.STATE_STATUSES[self.state_group]
            if statuses:
                queryset = queryset.filter(status__in=statuses)
        if self.branch_filter.isdecimal():
            queryset = queryset.filter(branch_id=int(self.branch_filter))
        else:
            self.branch_filter = ""
        if self.course_filter.isdecimal():
            queryset = queryset.filter(course_id=int(self.course_filter))
        else:
            self.course_filter = ""
        if self.trainer_filter.isdecimal():
            queryset = queryset.filter(primary_trainer_id=int(self.trainer_filter))
        else:
            self.trainer_filter = ""
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        state_base = self.request.GET.copy()
        for parameter in ("page", "state", "status"):
            state_base.pop(parameter, None)
        state_tabs = []
        for value, label in self.STATE_GROUPS:
            parameters = state_base.copy()
            parameters["state"] = value
            state_tabs.append(
                {"value": value, "label": label, "query": parameters.urlencode()}
            )
        context.update(
            {
                "query": self.query,
                "status_filter": self.status_filter,
                "branch_filter": self.branch_filter,
                "course_filter": self.course_filter,
                "trainer_filter": self.trainer_filter,
                "status_choices": Enrollment.Status.choices,
                "state_group": self.state_group,
                "state_tabs": state_tabs,
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "courses": Course.objects.order_by("name"),
                "trainers": _staff_queryset_for(self.request.user).order_by(
                    "first_name", "last_name"
                ),
                "query_string": query_params.urlencode(),
            }
        )
        return context


class EnrollmentCreateView(ProtectedPermissionMixin, CreateView):
    model = Enrollment
    form_class = EnrollmentForm
    permission_required = "enrollments.add_enrollment"
    template_name = "enrollments/enrollment_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        kwargs["selected_student_id"] = (
            self.request.POST.get("student")
            if self.request.method == "POST"
            else self.request.GET.get("student")
        )
        return kwargs

    def get(self, request, *args, **kwargs):
        student_id = request.GET.get("student", "").strip()
        selected = None
        if student_id.isdecimal():
            selected = (
                _enrollment_student_queryset(request.user)
                .select_related("branch", "category")
                .filter(pk=int(student_id))
                .first()
            )
        if selected is not None:
            return super().get(request, *args, **kwargs)

        students = _enrollment_student_queryset(request.user).select_related(
            "branch", "category"
        )
        query = request.GET.get("q", "").strip()[:100]
        for term in query.split():
            students = students.filter(
                Q(student_code__icontains=term)
                | Q(reference_number__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
                | Q(phone__icontains=term)
                | Q(email__icontains=term)
            )
        branches = branches_for_user(request.user).order_by("branch_name")
        selected_branch = request.GET.get("branch", "").strip()
        if selected_branch.isdecimal() and branches.filter(
            pk=int(selected_branch)
        ).exists():
            students = students.filter(branch_id=int(selected_branch))
        else:
            selected_branch = ""
        student_page, pagination_query = paginate_collection(
            request,
            students.order_by("last_name", "first_name", "student_code"),
            per_page=20,
        )
        return render(
            request,
            "enrollments/enrollment_student_select.html",
            {
                "students": student_page,
                "student_page": student_page,
                "query": query,
                "branches": branches,
                "selected_branch": selected_branch,
                "pagination_query": pagination_query,
            },
        )

    def get_initial(self):
        initial = super().get_initial()
        initial["join_date"] = timezone.localdate()
        scope = get_enrollment_access_scope(self.request.user)
        if scope.branch_id is not None:
            initial["branch"] = scope.branch_id
            staff_profile = getattr(self.request.user, "staff_profile", None)
            if staff_profile and staff_profile.status == Staff.Status.ACTIVE:
                initial["primary_trainer"] = staff_profile.pk
        elif scope.is_global:
            active_branches = Branch.objects.filter(is_active=True)
            if active_branches.count() == 1:
                initial["branch"] = active_branches.first()

        student_id = self.request.GET.get("student", "")
        if student_id.isdecimal():
            student = (
                _enrollment_student_queryset(self.request.user)
                .filter(pk=int(student_id))
                .first()
            )
            if student:
                initial["student"] = student
                initial["branch"] = student.branch
        course_id = self.request.GET.get("course", "")
        if course_id.isdecimal():
            course = Course.objects.filter(pk=int(course_id), is_active=True).first()
            if course:
                initial["course"] = course
                initial["agreed_fee"] = course.default_fee
        return initial

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            create_fee_account(self.object, actor=self.request.user)
            log_event(
                action="ENROLLMENT_CREATE",
                obj=self.object,
                user=self.request.user,
                description=f"Created enrollment {self.object.enrollment_code}.",
                after_data=self.object,
            )
        messages.success(
            self.request,
            f"Enrollment {self.object.enrollment_code} was created.",
        )
        return response


def _enrollment_student_queryset(user):
    from students.models import Student

    queryset = Student.objects.filter(status=Student.Status.ACTIVE)
    scope = get_enrollment_access_scope(user)
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(branch_id=scope.branch_id)


class EnrollmentDetailView(ProtectedPermissionMixin, DetailView):
    model = Enrollment
    permission_required = "enrollments.view_enrollment"
    template_name = "enrollments/enrollment_detail.html"
    context_object_name = "enrollment"

    def get_queryset(self):
        return _enrollment_queryset_for(self.request.user).prefetch_related(
            Prefetch(
                "schedules",
                queryset=StudentSchedule.objects.order_by(
                    "day_of_week", "start_time", "id"
                ),
            ),
            Prefetch(
                "schedule_exceptions",
                queryset=ScheduleException.objects.select_related(
                    "source_schedule", "created_by"
                ).order_by("-created_at", "-id"),
            ),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        enrollment = context["enrollment"]
        if self.request.user.has_perm("progress.view_enrollmenttopicprogress"):
            from progress.services import progress_summary

            context["progress_summary"] = progress_summary(enrollment)
        if self.request.user.has_perm("attendance.view_attendancerecord"):
            from attendance.models import AttendanceRecord

            context["recent_attendance"] = (
                AttendanceRecord.objects.filter(enrollment=enrollment)
                .prefetch_related("segments")
                .order_by("-date", "-id")[:8]
            )
        if self.request.user.has_perm("fees.view_feeaccount"):
            from fees.models import FeeAccount

            context["fee_account"] = (
                FeeAccount.objects.with_totals()
                .filter(enrollment=enrollment)
                .first()
            )
        return context


class EnrollmentUpdateView(ProtectedPermissionMixin, UpdateView):
    model = Enrollment
    form_class = EnrollmentForm
    permission_required = "enrollments.change_enrollment"
    template_name = "enrollments/enrollment_form.html"

    def get_queryset(self):
        return _enrollment_queryset_for(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        before = model_snapshot(Enrollment.objects.get(pk=self.object.pk))
        with transaction.atomic():
            response = super().form_valid(form)
            sync_fee_account_from_enrollment(
                self.object,
                actor=self.request.user,
            )
            log_event(
                action="ENROLLMENT_UPDATE",
                obj=self.object,
                user=self.request.user,
                description=f"Updated enrollment {self.object.enrollment_code}.",
                before_data=before,
                after_data=self.object,
            )
        messages.success(self.request, "Enrollment details were updated.")
        return response


class EnrollmentStatusView(ProtectedPermissionMixin, View):
    permission_required = "enrollments.change_enrollment"
    http_method_names = ("post",)

    def post(self, request, pk):
        enrollment = get_object_or_404(_enrollment_queryset_for(request.user), pk=pk)
        before = model_snapshot(enrollment)
        requested_status = request.POST.get("status", "").strip().upper()
        if requested_status not in Enrollment.Status.values:
            return HttpResponseBadRequest("Invalid enrollment status.")

        enrollment.status = requested_status
        if requested_status == Enrollment.Status.COMPLETED:
            raw_date = request.POST.get("completion_date", "").strip()
            completion_date = parse_date(raw_date) if raw_date else timezone.localdate()
            if completion_date is None:
                return HttpResponseBadRequest("Invalid completion date.")
            enrollment.completion_date = completion_date
        else:
            if enrollment.certificate_status == Enrollment.CertificateStatus.ISSUED:
                return HttpResponseBadRequest(
                    "An enrollment with an issued certificate must remain completed."
                )
            enrollment.completion_date = None

        try:
            enrollment.full_clean()
        except ValidationError as error:
            return HttpResponseBadRequest(" ".join(error.messages))
        with transaction.atomic():
            enrollment.save(update_fields=("status", "completion_date", "updated_at"))
            log_event(
                action="ENROLLMENT_STATUS",
                obj=enrollment,
                user=request.user,
                description=(
                    f"Changed enrollment {enrollment.enrollment_code} status to "
                    f"{enrollment.get_status_display()}."
                ),
                before_data=before,
                after_data=enrollment,
            )
        messages.success(
            request,
            f"Enrollment status changed to {enrollment.get_status_display()}.",
        )
        return redirect(enrollment)


class NestedEnrollmentMixin:
    enrollment = None

    def get_enrollment(self):
        if self.enrollment is None:
            self.enrollment = get_object_or_404(
                _enrollment_queryset_for(self.request.user),
                pk=self.kwargs["enrollment_pk"],
            )
        return self.enrollment

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["enrollment"] = self.get_enrollment()
        return context


class ScheduleCreateView(
    NestedEnrollmentMixin,
    ProtectedPermissionMixin,
    CreateView,
):
    model = StudentSchedule
    form_class = StudentScheduleForm
    permission_required = "enrollments.add_studentschedule"
    template_name = "enrollments/schedule_form.html"

    def get_initial(self):
        initial = super().get_initial()
        initial["effective_from"] = self.get_enrollment().join_date
        return initial

    def form_valid(self, form):
        self.object = form.save(commit=False)
        self.object.enrollment = self.get_enrollment()
        try:
            self.object.full_clean()
        except ValidationError as error:
            _add_model_validation_errors(form, error)
            return self.form_invalid(form)
        with transaction.atomic():
            self.object.save()
            log_event(
                action="SCHEDULE_CREATE",
                obj=self.object,
                user=self.request.user,
                description=(
                    f"Added recurring schedule to "
                    f"{self.object.enrollment.enrollment_code}."
                ),
                after_data=self.object,
            )
        messages.success(self.request, "Recurring schedule was added.")
        return redirect(self.object)


class ScheduleUpdateView(ProtectedPermissionMixin, UpdateView):
    model = StudentSchedule
    form_class = StudentScheduleForm
    permission_required = "enrollments.change_studentschedule"
    template_name = "enrollments/schedule_form.html"

    def get_queryset(self):
        enrollment_queryset = scope_enrollment_queryset(
            Enrollment.objects.all(),
            user=self.request.user,
        )
        return StudentSchedule.objects.filter(
            enrollment__in=enrollment_queryset
        ).select_related("enrollment__student", "enrollment__course")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["enrollment"] = self.object.enrollment
        return context

    def form_valid(self, form):
        before = model_snapshot(StudentSchedule.objects.get(pk=self.object.pk))
        with transaction.atomic():
            response = super().form_valid(form)
            log_event(
                action="SCHEDULE_UPDATE",
                obj=self.object,
                user=self.request.user,
                description=(
                    f"Updated recurring schedule for "
                    f"{self.object.enrollment.enrollment_code}."
                ),
                before_data=before,
                after_data=self.object,
            )
        messages.success(self.request, "Recurring schedule was updated.")
        return response


class ScheduleStatusView(ProtectedPermissionMixin, View):
    permission_required = "enrollments.change_studentschedule"
    http_method_names = ("post",)

    def post(self, request, pk):
        enrollment_queryset = scope_enrollment_queryset(
            Enrollment.objects.all(),
            user=request.user,
        )
        schedule = get_object_or_404(
            StudentSchedule.objects.select_related("enrollment").filter(
                enrollment__in=enrollment_queryset
            ),
            pk=pk,
        )
        before = model_snapshot(schedule)
        action = request.POST.get("action", "")
        if action == "deactivate":
            schedule.is_active = False
            message = "Recurring schedule was deactivated."
        elif action == "reactivate":
            schedule.is_active = True
            message = "Recurring schedule was reactivated."
        else:
            return HttpResponseBadRequest("Invalid schedule status action.")
        with transaction.atomic():
            schedule.save(update_fields=("is_active", "updated_at"))
            log_event(
                action="SCHEDULE_STATUS",
                obj=schedule,
                user=request.user,
                description=message,
                before_data=before,
                after_data=schedule,
            )
        messages.success(request, message)
        return redirect(schedule.enrollment)


class ExceptionCreateView(
    NestedEnrollmentMixin,
    ProtectedPermissionMixin,
    CreateView,
):
    model = ScheduleException
    form_class = ScheduleExceptionForm
    permission_required = "enrollments.add_scheduleexception"
    template_name = "enrollments/exception_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["enrollment"] = self.get_enrollment()
        return kwargs

    def form_valid(self, form):
        self.object = form.save(commit=False)
        self.object.enrollment = self.get_enrollment()
        self.object.created_by = self.request.user
        try:
            self.object.full_clean()
        except ValidationError as error:
            _add_model_validation_errors(form, error)
            return self.form_invalid(form)
        with transaction.atomic():
            self.object.save()
            log_event(
                action="EXCEPTION_CREATE",
                obj=self.object,
                user=self.request.user,
                description=(
                    f"Added schedule exception for "
                    f"{self.object.enrollment.enrollment_code}."
                ),
                after_data=self.object,
            )
        messages.success(self.request, "Schedule exception was added.")
        return redirect(self.object)


class ExceptionUpdateView(ProtectedPermissionMixin, UpdateView):
    model = ScheduleException
    form_class = ScheduleExceptionForm
    permission_required = "enrollments.change_scheduleexception"
    template_name = "enrollments/exception_form.html"

    def get_queryset(self):
        enrollment_queryset = scope_enrollment_queryset(
            Enrollment.objects.all(),
            user=self.request.user,
        )
        return ScheduleException.objects.filter(
            enrollment__in=enrollment_queryset
        ).select_related(
            "enrollment__student",
            "enrollment__course",
            "source_schedule",
        )

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["enrollment"] = self.object.enrollment
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["enrollment"] = self.object.enrollment
        return context

    def form_valid(self, form):
        before = model_snapshot(ScheduleException.objects.get(pk=self.object.pk))
        with transaction.atomic():
            response = super().form_valid(form)
            log_event(
                action="EXCEPTION_UPDATE",
                obj=self.object,
                user=self.request.user,
                description=(
                    f"Corrected schedule exception for "
                    f"{self.object.enrollment.enrollment_code}."
                ),
                before_data=before,
                after_data=self.object,
            )
        messages.success(self.request, "Schedule exception was updated.")
        return response


class ExceptionStatusView(ProtectedPermissionMixin, View):
    permission_required = "enrollments.change_scheduleexception"
    http_method_names = ("post",)

    def post(self, request, pk):
        enrollment_queryset = scope_enrollment_queryset(
            Enrollment.objects.all(),
            user=request.user,
        )
        exception = get_object_or_404(
            ScheduleException.objects.select_related("enrollment").filter(
                enrollment__in=enrollment_queryset
            ),
            pk=pk,
        )
        before = model_snapshot(exception)
        action = request.POST.get("action", "")
        if action == "deactivate":
            exception.is_active = False
            message = "Schedule exception was voided."
        elif action == "reactivate":
            exception.is_active = True
            message = "Schedule exception was reactivated."
        else:
            return HttpResponseBadRequest("Invalid exception status action.")

        with transaction.atomic():
            exception.save(update_fields=("is_active", "updated_at"))
            log_event(
                action="EXCEPTION_STATUS",
                obj=exception,
                user=request.user,
                description=message,
                before_data=before,
                after_data=exception,
            )
        messages.success(request, message)
        return redirect(exception.enrollment)


class ExpectedSessionsView(ProtectedPermissionMixin, TemplateView):
    permission_required = "enrollments.view_enrollment"
    template_name = "enrollments/expected_today.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        data = self.request.GET if self.request.GET else None
        form = ExpectedSessionsFilterForm(
            data=data,
            user=self.request.user,
            initial={"date": timezone.localdate()},
        )
        sessions = ()
        selected_date = timezone.localdate()
        if form.is_valid():
            selected_date = form.cleaned_data["date"]
            sessions = expected_sessions_for_date(
                selected_date,
                branch=form.cleaned_data["branch"],
                user=self.request.user,
            )
        session_count = len(sessions)
        enrollment_count = len({item.enrollment.pk for item in sessions})
        student_count = len({item.student.pk for item in sessions})
        session_page, pagination_query = paginate_collection(
            self.request,
            sessions,
            per_page=25,
        )
        context.update(
            {
                "filter_form": form,
                "sessions": session_page,
                "session_page": session_page,
                "pagination_query": pagination_query,
                "selected_date": selected_date,
                "session_count": session_count,
                "enrollment_count": enrollment_count,
                "student_count": student_count,
                "is_today": selected_date == timezone.localdate(),
            }
        )
        return context


class ScheduleTemplateListView(ProtectedPermissionMixin, ListView):
    model = ScheduleTemplate
    permission_required = "enrollments.view_scheduletemplate"
    template_name = "enrollments/template_list.html"
    context_object_name = "schedule_templates"

    def get_queryset(self):
        return ScheduleTemplate.objects.prefetch_related(
            Prefetch(
                "rows",
                queryset=ScheduleTemplateRow.objects.order_by(
                    "sequence", "day_of_week", "start_time"
                ),
            )
        )


class ScheduleTemplateCreateView(ProtectedPermissionMixin, CreateView):
    model = ScheduleTemplate
    form_class = ScheduleTemplateForm
    permission_required = "enrollments.add_scheduletemplate"
    template_name = "enrollments/template_form.html"
    success_url = reverse_lazy("enrollments:template_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Schedule template was created.")
        return response


class ScheduleTemplateUpdateView(ProtectedPermissionMixin, UpdateView):
    model = ScheduleTemplate
    form_class = ScheduleTemplateForm
    permission_required = "enrollments.change_scheduletemplate"
    template_name = "enrollments/template_form.html"
    success_url = reverse_lazy("enrollments:template_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Schedule template was updated.")
        return response


class ScheduleTemplateStatusView(ProtectedPermissionMixin, View):
    permission_required = "enrollments.change_scheduletemplate"
    http_method_names = ("post",)

    def post(self, request, pk):
        schedule_template = get_object_or_404(ScheduleTemplate, pk=pk)
        action = request.POST.get("action", "")
        if action == "deactivate":
            schedule_template.is_active = False
            message = "Schedule template was deactivated."
        elif action == "reactivate":
            schedule_template.is_active = True
            message = "Schedule template was reactivated."
        else:
            return HttpResponseBadRequest("Invalid template status action.")
        schedule_template.save(update_fields=("is_active", "updated_at"))
        messages.success(request, message)
        return redirect("enrollments:template_list")


class NestedTemplateMixin:
    schedule_template = None

    def get_schedule_template(self):
        if self.schedule_template is None:
            self.schedule_template = get_object_or_404(
                ScheduleTemplate,
                pk=self.kwargs["template_pk"],
            )
        return self.schedule_template

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["schedule_template"] = self.get_schedule_template()
        return context


class ScheduleTemplateRowCreateView(
    NestedTemplateMixin,
    ProtectedPermissionMixin,
    CreateView,
):
    model = ScheduleTemplateRow
    form_class = ScheduleTemplateRowForm
    permission_required = "enrollments.add_scheduletemplaterow"
    template_name = "enrollments/template_row_form.html"

    def form_valid(self, form):
        self.object = form.save(commit=False)
        self.object.template = self.get_schedule_template()
        try:
            self.object.full_clean()
        except ValidationError as error:
            _add_model_validation_errors(form, error)
            return self.form_invalid(form)
        self.object.save()
        messages.success(self.request, "Schedule template row was added.")
        return redirect("enrollments:template_list")


class ScheduleTemplateRowUpdateView(ProtectedPermissionMixin, UpdateView):
    model = ScheduleTemplateRow
    form_class = ScheduleTemplateRowForm
    permission_required = "enrollments.change_scheduletemplaterow"
    template_name = "enrollments/template_row_form.html"
    success_url = reverse_lazy("enrollments:template_list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["schedule_template"] = self.object.template
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Schedule template row was updated.")
        return response


class ScheduleTemplateRowStatusView(ProtectedPermissionMixin, View):
    permission_required = "enrollments.change_scheduletemplaterow"
    http_method_names = ("post",)

    def post(self, request, pk):
        row = get_object_or_404(ScheduleTemplateRow, pk=pk)
        action = request.POST.get("action", "")
        if action == "deactivate":
            row.is_active = False
            message = "Template row was deactivated."
        elif action == "reactivate":
            row.is_active = True
            message = "Template row was reactivated."
        else:
            return HttpResponseBadRequest("Invalid template row status action.")
        row.save(update_fields=("is_active", "updated_at"))
        messages.success(request, message)
        return redirect("enrollments:template_list")


class ApplyScheduleTemplateView(
    NestedEnrollmentMixin,
    ProtectedPermissionMixin,
    FormView,
):
    form_class = ApplyScheduleTemplateForm
    permission_required = "enrollments.add_studentschedule"
    template_name = "enrollments/template_apply.html"

    def get_initial(self):
        initial = super().get_initial()
        initial["effective_from"] = self.get_enrollment().join_date
        return initial

    def form_valid(self, form):
        enrollment = self.get_enrollment()
        schedule_template = form.cleaned_data["template"]
        if form.cleaned_data["effective_from"] < enrollment.join_date:
            form.add_error(
                "effective_from",
                "Effective-from date cannot be before enrollment joining date.",
            )
            return self.form_invalid(form)

        rows = list(schedule_template.rows.filter(is_active=True))
        if not rows:
            form.add_error("template", "This template has no active rows.")
            return self.form_invalid(form)

        schedules = [
            StudentSchedule(
                enrollment=enrollment,
                day_of_week=row.day_of_week,
                start_time=row.start_time,
                end_time=row.end_time,
                effective_from=form.cleaned_data["effective_from"],
                effective_until=form.cleaned_data["effective_until"],
                notes=f"Applied from schedule template: {schedule_template.name}",
            )
            for row in rows
        ]
        try:
            for schedule in schedules:
                schedule.full_clean()
        except ValidationError as error:
            _add_model_validation_errors(form, error)
            return self.form_invalid(form)

        with transaction.atomic():
            for schedule in schedules:
                schedule.save()
                log_event(
                    action="SCHEDULE_CREATE",
                    obj=schedule,
                    user=self.request.user,
                    description=(
                        f"Applied template {schedule_template.name} to "
                        f"{enrollment.enrollment_code}."
                    ),
                    after_data=schedule,
                )
        messages.success(
            self.request,
            f"Applied {schedule_template.name}: {len(schedules)} schedule rows added.",
        )
        return redirect(enrollment)
