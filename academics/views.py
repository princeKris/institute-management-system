from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from .forms import CourseForm, CourseModuleForm, CourseTopicForm
from .models import Course, CourseModule, CourseTopic


class AcademicPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Redirect anonymous users to login and deny authenticated users with 403."""


def _target_status(request, current_status):
    requested = request.POST.get("is_active", "").strip().lower()
    if requested in {"1", "true", "active", "yes", "on"}:
        return True
    if requested in {"0", "false", "inactive", "no", "off"}:
        return False
    return not current_status


def _status_redirect(request, fallback_url):
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return HttpResponseRedirect(next_url)
    return redirect(fallback_url)


class CourseListView(AcademicPermissionMixin, ListView):
    model = Course
    permission_required = "academics.view_course"
    template_name = "academics/course_list.html"
    context_object_name = "courses"
    paginate_by = 20

    def get_queryset(self):
        queryset = super().get_queryset()
        query = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "").strip().lower()

        if query:
            queryset = queryset.filter(
                Q(course_code__icontains=query)
                | Q(name__icontains=query)
                | Q(description__icontains=query)
            )
        if status == "active":
            queryset = queryset.filter(is_active=True)
        elif status == "inactive":
            queryset = queryset.filter(is_active=False)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["query"] = self.request.GET.get("q", "").strip()
        context["status_filter"] = self.request.GET.get("status", "").strip().lower()
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context["pagination_query"] = query_params.urlencode()
        return context


class CourseDetailView(AcademicPermissionMixin, DetailView):
    model = Course
    permission_required = "academics.view_course"
    template_name = "academics/course_detail.html"
    context_object_name = "course"

    def get_queryset(self):
        return super().get_queryset().prefetch_related("modules__topics")


class CourseCreateView(AcademicPermissionMixin, CreateView):
    model = Course
    form_class = CourseForm
    permission_required = "academics.add_course"
    template_name = "academics/course_form.html"

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Course {self.object.course_code} was created.")
        return response


class CourseUpdateView(AcademicPermissionMixin, UpdateView):
    model = Course
    form_class = CourseForm
    permission_required = "academics.change_course"
    template_name = "academics/course_form.html"

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Course {self.object.course_code} was updated.")
        return response


class CourseToggleStatusView(AcademicPermissionMixin, View):
    permission_required = "academics.change_course"

    def post(self, request, pk):
        course = get_object_or_404(Course, pk=pk)
        course.is_active = _target_status(request, course.is_active)
        course.save(update_fields=("is_active", "updated_at"))
        state = "activated" if course.is_active else "deactivated"
        messages.success(request, f"Course {course.course_code} was {state}.")
        return _status_redirect(request, course.get_absolute_url())


class ModuleCreateView(AcademicPermissionMixin, CreateView):
    model = CourseModule
    form_class = CourseModuleForm
    permission_required = "academics.add_coursemodule"
    template_name = "academics/module_form.html"

    def get_course(self):
        if not hasattr(self, "course"):
            self.course = get_object_or_404(Course, pk=self.kwargs["course_pk"])
        return self.course

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["course"] = self.get_course()
        return kwargs

    def form_valid(self, form):
        form.instance.course = self.get_course()
        response = super().form_valid(form)
        messages.success(self.request, f"Module “{self.object.title}” was added.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["course"] = self.get_course()
        return context

    def get_success_url(self):
        return f"{self.get_course().get_absolute_url()}#module-{self.object.pk}"


class ModuleUpdateView(AcademicPermissionMixin, UpdateView):
    model = CourseModule
    form_class = CourseModuleForm
    permission_required = "academics.change_coursemodule"
    template_name = "academics/module_form.html"

    def get_queryset(self):
        return super().get_queryset().filter(course_id=self.kwargs["course_pk"])

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["course"] = self.object.course
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Module “{self.object.title}” was updated.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["course"] = self.object.course
        return context

    def get_success_url(self):
        return f"{self.object.course.get_absolute_url()}#module-{self.object.pk}"


class ModuleToggleStatusView(AcademicPermissionMixin, View):
    permission_required = "academics.change_coursemodule"

    def post(self, request, course_pk, pk):
        module = get_object_or_404(CourseModule, pk=pk, course_id=course_pk)
        module.is_active = _target_status(request, module.is_active)
        module.save(update_fields=("is_active", "updated_at"))
        state = "activated" if module.is_active else "deactivated"
        messages.success(request, f"Module “{module.title}” was {state}.")
        fallback = f"{module.course.get_absolute_url()}#module-{module.pk}"
        return _status_redirect(request, fallback)


class TopicCreateView(AcademicPermissionMixin, CreateView):
    model = CourseTopic
    form_class = CourseTopicForm
    permission_required = "academics.add_coursetopic"
    template_name = "academics/topic_form.html"

    def get_module(self):
        if not hasattr(self, "module"):
            self.module = get_object_or_404(
                CourseModule,
                pk=self.kwargs["module_pk"],
                course_id=self.kwargs["course_pk"],
            )
        return self.module

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["module"] = self.get_module()
        return kwargs

    def form_valid(self, form):
        form.instance.module = self.get_module()
        response = super().form_valid(form)
        messages.success(self.request, f"Topic “{self.object.title}” was added.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["module"] = self.get_module()
        context["course"] = self.module.course
        return context

    def get_success_url(self):
        return f"{self.get_module().course.get_absolute_url()}#topic-{self.object.pk}"


class TopicUpdateView(AcademicPermissionMixin, UpdateView):
    model = CourseTopic
    form_class = CourseTopicForm
    permission_required = "academics.change_coursetopic"
    template_name = "academics/topic_form.html"

    def get_queryset(self):
        return super().get_queryset().filter(
            module_id=self.kwargs["module_pk"],
            module__course_id=self.kwargs["course_pk"],
        )

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["module"] = self.object.module
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Topic “{self.object.title}” was updated.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["module"] = self.object.module
        context["course"] = self.object.module.course
        return context

    def get_success_url(self):
        return f"{self.object.module.course.get_absolute_url()}#topic-{self.object.pk}"


class TopicToggleStatusView(AcademicPermissionMixin, View):
    permission_required = "academics.change_coursetopic"

    def post(self, request, course_pk, module_pk, pk):
        topic = get_object_or_404(
            CourseTopic,
            pk=pk,
            module_id=module_pk,
            module__course_id=course_pk,
        )
        topic.is_active = _target_status(request, topic.is_active)
        topic.save(update_fields=("is_active", "updated_at"))
        state = "activated" if topic.is_active else "deactivated"
        messages.success(request, f"Topic “{topic.title}” was {state}.")
        fallback = f"{topic.module.course.get_absolute_url()}#topic-{topic.pk}"
        return _status_redirect(request, fallback)
