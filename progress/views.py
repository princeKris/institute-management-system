from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import ListView, TemplateView

from academics.models import Course, CourseModule, CourseTopic
from enrollments.access import branches_for_user, scope_enrollment_queryset
from enrollments.models import Enrollment

from .forms import TopicProgressUpdateForm
from .models import EnrollmentTopicProgress
from .services import (
    ensure_enrollment_topic_progress,
    progress_summary,
    update_topic_progress,
)


class ProtectedPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Redirect anonymous users and deny authenticated users without permission."""


def _scoped_enrollments(user):
    return scope_enrollment_queryset(
        Enrollment.objects.select_related(
            "student", "course", "branch", "primary_trainer"
        ),
        user=user,
    )


class ProgressListView(ProtectedPermissionMixin, ListView):
    model = Enrollment
    permission_required = "progress.view_enrollmenttopicprogress"
    template_name = "progress/progress_list.html"
    context_object_name = "enrollments"
    paginate_by = 20

    def get_queryset(self):
        queryset = _scoped_enrollments(self.request.user).annotate(
            active_topic_count=Count(
                "course__modules__topics",
                filter=Q(
                    course__modules__is_active=True,
                    course__modules__topics__is_active=True,
                ),
                distinct=True,
            ),
            completed_topic_count=Count(
                "topic_progress",
                filter=Q(
                    topic_progress__status=EnrollmentTopicProgress.Status.COMPLETED,
                    topic_progress__topic__is_active=True,
                    topic_progress__topic__module__is_active=True,
                ),
                distinct=True,
            ),
        )
        self.query = self.request.GET.get("q", "").strip()[:100]
        self.branch_filter = self.request.GET.get("branch", "").strip()
        self.course_filter = self.request.GET.get("course", "").strip()
        self.status_filter = self.request.GET.get("status", "").strip().upper()
        for term in self.query.split():
            queryset = queryset.filter(
                Q(enrollment_code__icontains=term)
                | Q(student__student_code__icontains=term)
                | Q(student__first_name__icontains=term)
                | Q(student__last_name__icontains=term)
                | Q(student__phone__icontains=term)
                | Q(course__course_code__icontains=term)
                | Q(course__name__icontains=term)
            )
        if self.branch_filter.isdecimal():
            queryset = queryset.filter(branch_id=int(self.branch_filter))
        else:
            self.branch_filter = ""
        if self.course_filter.isdecimal():
            queryset = queryset.filter(course_id=int(self.course_filter))
        else:
            self.course_filter = ""
        if self.status_filter in Enrollment.Status.values:
            queryset = queryset.filter(status=self.status_filter)
        else:
            self.status_filter = ""
        return queryset.order_by("-join_date", "-id")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "query": self.query,
                "branch_filter": self.branch_filter,
                "course_filter": self.course_filter,
                "status_filter": self.status_filter,
                "branches": branches_for_user(self.request.user).order_by(
                    "branch_name"
                ),
                "courses": Course.objects.order_by("name"),
                "status_choices": Enrollment.Status.choices,
                "query_string": query_params.urlencode(),
            }
        )
        return context


class EnrollmentProgressContextMixin:
    enrollment = None

    def get_enrollment(self):
        if self.enrollment is None:
            self.enrollment = get_object_or_404(
                _scoped_enrollments(self.request.user),
                pk=self.kwargs["pk"],
            )
        return self.enrollment

    def build_progress_context(self):
        enrollment = self.get_enrollment()
        ensure_enrollment_topic_progress(enrollment)
        progress_queryset = EnrollmentTopicProgress.objects.filter(
            enrollment=enrollment
        ).select_related("last_trainer")
        modules = list(
            CourseModule.objects.filter(
                course=enrollment.course,
                is_active=True,
            )
            .order_by("sequence", "id")
            .prefetch_related(
                Prefetch(
                    "topics",
                    queryset=CourseTopic.objects.filter(is_active=True)
                    .order_by("sequence", "id")
                    .prefetch_related(
                        Prefetch(
                            "enrollment_progress",
                            queryset=progress_queryset,
                            to_attr="current_enrollment_progress",
                        )
                    ),
                )
            )
        )
        for module in modules:
            for topic in module.topics.all():
                topic.progress_record = topic.current_enrollment_progress[0]
                topic.progress_form = TopicProgressUpdateForm(
                    instance=topic.progress_record,
                    enrollment=enrollment,
                    user=self.request.user,
                    prefix=f"topic-{topic.pk}",
                )
        return {
            "enrollment": enrollment,
            "modules": modules,
            "summary": progress_summary(enrollment),
        }


class ProgressDetailView(
    EnrollmentProgressContextMixin,
    ProtectedPermissionMixin,
    TemplateView,
):
    permission_required = "progress.view_enrollmenttopicprogress"
    template_name = "progress/progress_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.build_progress_context())
        return context


class CompletionReviewView(
    EnrollmentProgressContextMixin,
    ProtectedPermissionMixin,
    TemplateView,
):
    permission_required = "progress.view_enrollmenttopicprogress"
    template_name = "progress/completion_review.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.build_progress_context())
        context["incomplete_progress"] = EnrollmentTopicProgress.objects.filter(
            enrollment=context["enrollment"],
            topic__is_active=True,
            topic__module__is_active=True,
        ).exclude(status=EnrollmentTopicProgress.Status.COMPLETED).select_related(
            "topic__module"
        )
        return context


class TopicProgressUpdateView(ProtectedPermissionMixin, View):
    permission_required = "progress.change_enrollmenttopicprogress"
    http_method_names = ("post",)

    def post(self, request, enrollment_pk, topic_pk):
        enrollment = get_object_or_404(
            _scoped_enrollments(request.user),
            pk=enrollment_pk,
        )
        topic = get_object_or_404(
            CourseTopic.objects.select_related("module"),
            pk=topic_pk,
            module__course_id=enrollment.course_id,
            module__is_active=True,
            is_active=True,
        )
        ensure_enrollment_topic_progress(enrollment)
        progress = get_object_or_404(
            EnrollmentTopicProgress,
            enrollment=enrollment,
            topic=topic,
        )
        form = TopicProgressUpdateForm(
            request.POST,
            instance=progress,
            enrollment=enrollment,
            user=request.user,
            prefix=f"topic-{topic.pk}",
        )
        if not form.is_valid():
            messages.error(
                request,
                "Progress was not updated: "
                + " ".join(
                    message
                    for errors in form.errors.values()
                    for message in errors
                ),
            )
            return redirect("progress:progress_detail", pk=enrollment.pk)
        try:
            updated = update_topic_progress(
                enrollment,
                topic,
                status=form.cleaned_data["status"],
                actor=request.user,
                started_at=form.cleaned_data["started_at"],
                completed_at=form.cleaned_data["completed_at"],
                trainer=form.cleaned_data["last_trainer"],
                notes=form.cleaned_data["notes"],
            )
        except ValidationError as error:
            return HttpResponseBadRequest(" ".join(error.messages))
        messages.success(
            request,
            f"{topic.title} marked {updated.get_status_display().lower()}.",
        )
        return redirect("progress:progress_detail", pk=enrollment.pk)
