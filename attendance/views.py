from dataclasses import dataclass, field
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import Prefetch, Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import DetailView, FormView, ListView, TemplateView

from core.pagination import paginate_collection
from enrollments.access import branches_for_user, scope_enrollment_queryset
from enrollments.models import Enrollment
from enrollments.services import expected_sessions_for_date
from staff.models import Staff

from .access import scope_attendance_queryset, scope_segment_queryset
from .forms import (
    AttendanceCorrectionForm,
    AttendanceSegmentCorrectionForm,
    AttendanceTopicForm,
    CheckInForm,
    MarkStatusForm,
)
from .models import AttendanceRecord, AttendanceSegment
from .services import (
    check_in,
    check_out,
    correct_record,
    correct_segment,
    mark_status,
    record_topic,
)


class AttendancePermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Redirect anonymous users and deny authenticated users without permission."""


@dataclass
class TodayExpectedRow:
    enrollment: Enrollment
    start_time: object
    end_time: object
    source_values: set = field(default_factory=set)
    time_slots: list = field(default_factory=list)
    record: AttendanceRecord | None = None
    open_segment: AttendanceSegment | None = None
    trainers: tuple = ()
    default_trainer_id: int | None = None

    @property
    def source_label(self):
        labels = dict(AttendanceRecord.Source.choices)
        return ", ".join(labels.get(value, value) for value in sorted(self.source_values))


@dataclass
class WalkInRow:
    enrollment: Enrollment
    record: AttendanceRecord | None
    open_segment: AttendanceSegment | None
    trainers: tuple
    default_trainer_id: int | None


def _record_queryset_for(user):
    segments = AttendanceSegment.objects.select_related("trainer").order_by(
        "check_in", "id"
    )
    return scope_attendance_queryset(
        AttendanceRecord.objects.select_related(
            "enrollment__student",
            "enrollment__course",
            "enrollment__branch",
            "enrollment__primary_trainer",
            "created_by",
        ).prefetch_related(Prefetch("segments", queryset=segments)),
        user,
    )


def _enrollment_queryset_for(user):
    return scope_enrollment_queryset(
        Enrollment.objects.select_related(
            "student", "course", "branch", "primary_trainer"
        ),
        user=user,
    )


def _prepare_record(record):
    segments = list(record.segments.all())
    record.first_segment = segments[0] if segments else None
    record.last_segment = segments[-1] if segments else None
    record.open_segment = next(
        (segment for segment in reversed(segments) if segment.check_out is None),
        None,
    )
    record.has_completed_segment = any(
        segment.check_out is not None for segment in segments
    )
    record.completed_duration = sum(
        (
            segment.check_out - segment.check_in
            for segment in segments
            if segment.check_out is not None
        ),
        timedelta(),
    )
    return record


def _default_trainer_id(user, enrollment):
    staff_profile = getattr(user, "staff_profile", None)
    if (
        staff_profile
        and staff_profile.branch_id == enrollment.branch_id
        and staff_profile.status == Staff.Status.ACTIVE
    ):
        return staff_profile.pk
    return enrollment.primary_trainer_id


def _safe_redirect(request, fallback):
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return HttpResponseRedirect(next_url)
    return redirect(fallback)


def _add_validation_errors(form, error):
    if hasattr(error, "message_dict"):
        for field_name, errors in error.message_dict.items():
            target = field_name if field_name in form.fields else None
            for message in errors:
                form.add_error(target, message)
    else:
        form.add_error(None, error)


def _show_validation_messages(request, form):
    for field_name, errors in form.errors.items():
        label = form.fields[field_name].label if field_name in form.fields else "Attendance"
        for error in errors:
            messages.error(request, f"{label}: {error}")


class AttendanceTodayView(AttendancePermissionMixin, TemplateView):
    permission_required = "attendance.view_attendancerecord"
    template_name = "attendance/attendance_today.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        on_date = timezone.localdate()
        selected_branch = self.request.GET.get("branch", "").strip()
        branches = branches_for_user(self.request.user).order_by("branch_name")
        branch_id = int(selected_branch) if selected_branch.isdecimal() else None
        if branch_id and not branches.filter(pk=branch_id).exists():
            branch_id = None
            selected_branch = ""

        sessions = expected_sessions_for_date(
            on_date,
            user=self.request.user,
            branch=branch_id,
        )
        records = _record_queryset_for(self.request.user).filter(date=on_date)
        if branch_id:
            records = records.filter(enrollment__branch_id=branch_id)
        records = [_prepare_record(record) for record in records]
        record_by_enrollment = {
            record.enrollment_id: record for record in records
        }

        rows_by_enrollment = {}
        for session in sessions:
            row = rows_by_enrollment.get(session.enrollment.pk)
            if row is None:
                row = TodayExpectedRow(
                    enrollment=session.enrollment,
                    start_time=session.start_time,
                    end_time=session.end_time,
                    source_values={session.source},
                    time_slots=[(session.start_time, session.end_time)],
                )
                rows_by_enrollment[session.enrollment.pk] = row
            else:
                row.start_time = min(row.start_time, session.start_time)
                row.end_time = max(row.end_time, session.end_time)
                row.source_values.add(session.source)
                row.time_slots.append((session.start_time, session.end_time))

        relevant_branch_ids = {
            row.enrollment.branch_id for row in rows_by_enrollment.values()
        }
        relevant_branch_ids.update(record.enrollment.branch_id for record in records)

        query = self.request.GET.get("q", "").strip()[:100]
        walk_in_enrollments = []
        if query:
            queryset = _enrollment_queryset_for(self.request.user).filter(
                status=Enrollment.Status.ACTIVE,
                student__status="ACTIVE",
            )
            if branch_id:
                queryset = queryset.filter(branch_id=branch_id)
            for term in query.split():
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
            walk_in_enrollments = list(queryset.order_by("student__first_name", "student__last_name")[:20])
            relevant_branch_ids.update(
                enrollment.branch_id for enrollment in walk_in_enrollments
            )

        trainers_by_branch = {}
        trainers = Staff.objects.filter(
            branch_id__in=relevant_branch_ids,
            status=Staff.Status.ACTIVE,
        ).order_by("first_name", "last_name", "staff_code")
        for trainer in trainers:
            trainers_by_branch.setdefault(trainer.branch_id, []).append(trainer)

        expected_rows = list(rows_by_enrollment.values())
        expected_rows.sort(
            key=lambda row: (
                row.start_time,
                row.enrollment.student.first_name,
                row.enrollment.student.last_name,
            )
        )
        for row in expected_rows:
            row.record = record_by_enrollment.get(row.enrollment.pk)
            row.open_segment = row.record.open_segment if row.record else None
            row.trainers = tuple(trainers_by_branch.get(row.enrollment.branch_id, ()))
            row.default_trainer_id = _default_trainer_id(
                self.request.user, row.enrollment
            )

        walk_in_rows = []
        for enrollment in walk_in_enrollments:
            record = record_by_enrollment.get(enrollment.pk)
            walk_in_rows.append(
                WalkInRow(
                    enrollment=enrollment,
                    record=record,
                    open_segment=record.open_segment if record else None,
                    trainers=tuple(trainers_by_branch.get(enrollment.branch_id, ())),
                    default_trainer_id=_default_trainer_id(
                        self.request.user, enrollment
                    ),
                )
            )

        excused_statuses = {
            AttendanceRecord.Status.LEAVE,
            AttendanceRecord.Status.CANCELLED,
            AttendanceRecord.Status.HOLIDAY,
        }
        not_arrived = [
            row
            for row in expected_rows
            if not row.open_segment
            and not (row.record and row.record.has_completed_segment)
            and not (row.record and row.record.status in excused_statuses)
        ]
        currently_in = [record for record in records if record.open_segment]
        completed = [
            record
            for record in records
            if record.has_completed_segment and not record.open_segment
        ]
        expected_count = len(expected_rows)
        currently_in_count = len(currently_in)
        completed_count = len(completed)
        expected_page, expected_query = paginate_collection(
            self.request,
            expected_rows,
            per_page=25,
            parameter="expected_page",
        )
        currently_in_page, currently_in_query = paginate_collection(
            self.request,
            currently_in,
            per_page=15,
            parameter="in_page",
        )
        completed_page, completed_query = paginate_collection(
            self.request,
            completed,
            per_page=15,
            parameter="completed_page",
        )

        context.update(
            {
                "on_date": on_date,
                "branches": branches,
                "selected_branch": selected_branch,
                "expected_rows": expected_page,
                "expected_count": expected_count,
                "expected_query": expected_query,
                "not_arrived": not_arrived,
                "currently_in": currently_in_page,
                "currently_in_count": currently_in_count,
                "currently_in_query": currently_in_query,
                "completed": completed_page,
                "completed_count": completed_count,
                "completed_query": completed_query,
                "walk_in_query": query,
                "walk_in_rows": walk_in_rows,
                "status_choices": AttendanceRecord.Status.choices,
            }
        )
        return context


class AttendanceHistoryView(AttendancePermissionMixin, ListView):
    model = AttendanceRecord
    permission_required = "attendance.view_attendancerecord"
    template_name = "attendance/attendance_history.html"
    context_object_name = "attendance_records"
    paginate_by = 25

    def get_queryset(self):
        queryset = _record_queryset_for(self.request.user)
        self.query = self.request.GET.get("q", "").strip()[:100]
        self.status_filter = self.request.GET.get("status", "").strip().upper()
        self.source_filter = self.request.GET.get("source", "").strip().upper()
        self.branch_filter = self.request.GET.get("branch", "").strip()
        self.date_from = parse_date(self.request.GET.get("date_from", ""))
        self.date_to = parse_date(self.request.GET.get("date_to", ""))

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
        if self.status_filter in AttendanceRecord.Status.values:
            queryset = queryset.filter(status=self.status_filter)
        else:
            self.status_filter = ""
        if self.source_filter in AttendanceRecord.Source.values:
            queryset = queryset.filter(source=self.source_filter)
        else:
            self.source_filter = ""
        if self.branch_filter.isdecimal():
            queryset = queryset.filter(enrollment__branch_id=int(self.branch_filter))
        else:
            self.branch_filter = ""
        if self.date_from:
            queryset = queryset.filter(date__gte=self.date_from)
        if self.date_to:
            queryset = queryset.filter(date__lte=self.date_to)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for record in context["attendance_records"]:
            _prepare_record(record)
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "query": self.query,
                "status_filter": self.status_filter,
                "source_filter": self.source_filter,
                "branch_filter": self.branch_filter,
                "date_from": self.date_from.isoformat() if self.date_from else "",
                "date_to": self.date_to.isoformat() if self.date_to else "",
                "status_choices": AttendanceRecord.Status.choices,
                "source_choices": AttendanceRecord.Source.choices,
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "query_string": query_params.urlencode(),
            }
        )
        return context


class AttendanceDetailView(AttendancePermissionMixin, DetailView):
    model = AttendanceRecord
    permission_required = "attendance.view_attendancerecord"
    template_name = "attendance/attendance_detail.html"
    context_object_name = "attendance_record"

    def get_queryset(self):
        return scope_attendance_queryset(
            AttendanceRecord.objects.select_related(
                "enrollment__student",
                "enrollment__course",
                "enrollment__branch",
                "created_by",
            ).prefetch_related(
                Prefetch(
                    "segments",
                    queryset=AttendanceSegment.objects.select_related(
                        "trainer"
                    ).order_by("check_in", "id"),
                ),
                "topics_covered__topic__module",
            ),
            self.request.user,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        _prepare_record(context["attendance_record"])
        context["topic_form"] = AttendanceTopicForm(
            attendance_record=context["attendance_record"]
        )
        return context


class AttendanceCheckInView(AttendancePermissionMixin, View):
    permission_required = (
        "attendance.add_attendancerecord",
        "attendance.change_attendancerecord",
        "attendance.add_attendancesegment",
    )
    http_method_names = ("post",)

    def post(self, request, enrollment_pk):
        enrollment = get_object_or_404(
            _enrollment_queryset_for(request.user),
            pk=enrollment_pk,
            status=Enrollment.Status.ACTIVE,
        )
        form = CheckInForm(
            request.POST,
            enrollment=enrollment,
            user=request.user,
        )
        if form.is_valid():
            try:
                segment = check_in(
                    enrollment,
                    actor=request.user,
                    trainer=form.cleaned_data["trainer"],
                    notes=form.cleaned_data["notes"],
                    status=(
                        AttendanceRecord.Status.LATE
                        if form.cleaned_data["mark_as_late"]
                        else None
                    ),
                )
            except ValidationError as error:
                _add_validation_errors(form, error)
            else:
                messages.success(
                    request,
                    f"Checked in {enrollment.student.full_name} at "
                    f"{timezone.localtime(segment.check_in):%H:%M}.",
                )
                return _safe_redirect(request, "attendance:attendance_today")
        _show_validation_messages(request, form)
        return _safe_redirect(request, "attendance:attendance_today")


class AttendanceCheckOutView(AttendancePermissionMixin, View):
    permission_required = "attendance.change_attendancesegment"
    http_method_names = ("post",)

    def post(self, request, pk):
        segment = get_object_or_404(
            scope_segment_queryset(
                AttendanceSegment.objects.select_related(
                    "attendance_record__enrollment__student"
                ),
                request.user,
            ),
            pk=pk,
        )
        try:
            segment = check_out(segment, actor=request.user)
        except ValidationError as error:
            messages.error(request, "; ".join(error.messages))
        else:
            messages.success(
                request,
                f"Checked out {segment.attendance_record.enrollment.student.full_name} "
                f"at {timezone.localtime(segment.check_out):%H:%M}.",
            )
        return _safe_redirect(request, segment.attendance_record.get_absolute_url())


class AttendanceMarkStatusView(AttendancePermissionMixin, View):
    permission_required = (
        "attendance.add_attendancerecord",
        "attendance.change_attendancerecord",
    )
    http_method_names = ("post",)

    def post(self, request, enrollment_pk):
        enrollment = get_object_or_404(
            _enrollment_queryset_for(request.user),
            pk=enrollment_pk,
            status=Enrollment.Status.ACTIVE,
        )
        form = MarkStatusForm(request.POST)
        if form.is_valid():
            try:
                record = mark_status(
                    enrollment,
                    timezone.localdate(),
                    form.cleaned_data["status"],
                    actor=request.user,
                    notes=form.cleaned_data["notes"],
                )
            except ValidationError as error:
                _add_validation_errors(form, error)
            else:
                messages.success(
                    request,
                    f"Marked {enrollment.student.full_name} as "
                    f"{record.get_status_display().lower()}.",
                )
                return _safe_redirect(request, "attendance:attendance_today")
        _show_validation_messages(request, form)
        return _safe_redirect(request, "attendance:attendance_today")


class AttendanceCorrectionView(AttendancePermissionMixin, FormView):
    permission_required = "attendance.change_attendancerecord"
    template_name = "attendance/attendance_correction.html"
    form_class = AttendanceCorrectionForm

    def get_record(self):
        if not hasattr(self, "attendance_record"):
            self.attendance_record = get_object_or_404(
                _record_queryset_for(self.request.user),
                pk=self.kwargs["pk"],
            )
        return self.attendance_record

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["attendance_record"] = self.get_record()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["attendance_record"] = self.get_record()
        return context

    def form_valid(self, form):
        try:
            record = correct_record(
                self.get_record(),
                actor=self.request.user,
                reason=form.cleaned_data["reason"],
                status=form.cleaned_data["status"],
                scheduled_start_snapshot=form.cleaned_data[
                    "scheduled_start_snapshot"
                ],
                scheduled_end_snapshot=form.cleaned_data["scheduled_end_snapshot"],
                source=form.cleaned_data["source"],
                notes=form.cleaned_data["notes"],
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(self.request, "Attendance correction was saved and audited.")
        return redirect(record)


class AttendanceSegmentCorrectionView(AttendancePermissionMixin, FormView):
    permission_required = "attendance.change_attendancesegment"
    template_name = "attendance/attendance_segment_correction.html"
    form_class = AttendanceSegmentCorrectionForm

    def get_segment(self):
        if not hasattr(self, "attendance_segment"):
            self.attendance_segment = get_object_or_404(
                scope_segment_queryset(
                    AttendanceSegment.objects.select_related(
                        "attendance_record__enrollment__student",
                        "attendance_record__enrollment__branch",
                        "trainer",
                    ),
                    self.request.user,
                ),
                pk=self.kwargs["pk"],
            )
        return self.attendance_segment

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["attendance_segment"] = self.get_segment()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["attendance_segment"] = self.get_segment()
        context["attendance_record"] = self.get_segment().attendance_record
        return context

    def form_valid(self, form):
        try:
            segment = correct_segment(
                self.get_segment(),
                actor=self.request.user,
                reason=form.cleaned_data["reason"],
                check_in=form.cleaned_data["check_in"],
                check_out=form.cleaned_data["check_out"],
                trainer=form.cleaned_data["trainer"],
                notes=form.cleaned_data["notes"],
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            return self.form_invalid(form)
        messages.success(
            self.request,
            "Attendance segment correction was saved and audited.",
        )
        return redirect(segment.attendance_record)


class AttendanceTopicAddView(AttendancePermissionMixin, FormView):
    permission_required = (
        "attendance.add_attendancetopic",
        "attendance.change_attendancetopic",
    )
    form_class = AttendanceTopicForm
    http_method_names = ("post",)

    def get_record(self):
        if not hasattr(self, "attendance_record"):
            self.attendance_record = get_object_or_404(
                _record_queryset_for(self.request.user),
                pk=self.kwargs["record_pk"],
            )
        return self.attendance_record

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["attendance_record"] = self.get_record()
        return kwargs

    def form_valid(self, form):
        try:
            coverage = record_topic(
                self.get_record(),
                form.cleaned_data["topic"],
                actor=self.request.user,
                coverage_status=form.cleaned_data["coverage_status"],
                notes=form.cleaned_data["notes"],
            )
        except ValidationError as error:
            _add_validation_errors(form, error)
            _show_validation_messages(self.request, form)
        else:
            messages.success(
                self.request,
                f'Recorded coverage for "{coverage.topic.title}".',
            )
        return redirect(self.get_record())

    def form_invalid(self, form):
        _show_validation_messages(self.request, form)
        return redirect(self.get_record())
