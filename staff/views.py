from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from audit.services import log_event, model_snapshot
from core.models import Branch

from .access import can_manage_protected_logins, get_staff_branch_scope
from .forms import StaffForm
from .models import Staff
from .services import set_staff_active


class StaffPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Redirect anonymous users and deny logged-in users without permission."""

    def get_staff_branch_scope(self):
        if not hasattr(self, "_staff_branch_scope"):
            self._staff_branch_scope = get_staff_branch_scope(self.request.user)
        return self._staff_branch_scope

    def scope_staff_queryset(self, queryset):
        return self.get_staff_branch_scope().apply_to_staff(queryset)

    def scope_branch_queryset(self, queryset):
        return self.get_staff_branch_scope().apply_to_branches(queryset)

    def add_branch_scope_to_form_kwargs(self, kwargs):
        scope = self.get_staff_branch_scope()
        kwargs.update(
            {
                "branch_restricted": scope.restricted,
                "allowed_branch_id": scope.branch_id,
                "can_manage_user_links": self.request.user.has_perm(
                    "auth.change_user"
                ),
                "can_manage_protected_logins": can_manage_protected_logins(
                    self.request.user
                ),
            }
        )
        return kwargs


class StaffListView(StaffPermissionMixin, ListView):
    model = Staff
    permission_required = "staff.view_staff"
    template_name = "staff/staff_list.html"
    context_object_name = "staff_members"
    paginate_by = 15

    def get_queryset(self):
        queryset = self.scope_staff_queryset(
            Staff.objects.select_related("branch", "user")
        )
        self.search_query = self.request.GET.get("q", "").strip()[:100]
        self.status_filter = self.request.GET.get("status", "").strip().upper()
        self.branch_filter = self.request.GET.get("branch", "").strip()

        for term in self.search_query.split():
            queryset = queryset.filter(
                Q(staff_code__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
                | Q(phone__icontains=term)
                | Q(email__icontains=term)
                | Q(designation__icontains=term)
                | Q(specialization__icontains=term)
            )

        valid_statuses = {choice for choice, _label in Staff.Status.choices}
        if self.status_filter in valid_statuses:
            queryset = queryset.filter(status=self.status_filter)
        else:
            self.status_filter = ""

        if self.branch_filter.isdecimal():
            queryset = queryset.filter(branch_id=int(self.branch_filter))
        else:
            self.branch_filter = ""

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        context.update(
            {
                "search_query": self.search_query,
                "status_filter": self.status_filter,
                "branch_filter": self.branch_filter,
                "status_choices": Staff.Status.choices,
                "branches": self.scope_branch_queryset(
                    Branch.objects.order_by("branch_name")
                ),
                "filter_query": query_params.urlencode(),
            }
        )
        return context


class StaffDetailView(StaffPermissionMixin, DetailView):
    model = Staff
    permission_required = "staff.view_staff"
    template_name = "staff/staff_detail.html"
    context_object_name = "staff_member"

    def get_queryset(self):
        return self.scope_staff_queryset(
            Staff.objects.select_related("branch", "user")
        )


class StaffCreateView(StaffPermissionMixin, CreateView):
    model = Staff
    form_class = StaffForm
    permission_required = "staff.add_staff"
    template_name = "staff/staff_form.html"

    def get_form_kwargs(self):
        return self.add_branch_scope_to_form_kwargs(super().get_form_kwargs())

    def get_initial(self):
        initial = super().get_initial()
        scope = self.get_staff_branch_scope()
        if scope.restricted:
            if scope.branch_id is not None:
                initial["branch"] = scope.branch_id
            return initial

        linked_staff = getattr(self.request.user, "staff_profile", None)
        if linked_staff:
            initial["branch"] = linked_staff.branch
        else:
            active_branches = Branch.objects.filter(is_active=True)
            if active_branches.count() == 1:
                initial["branch"] = active_branches.first()
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        log_event(
            action="STAFF_CREATE",
            obj=self.object,
            user=self.request.user,
            description=f"Created staff member {self.object.staff_code}.",
            after_data=self.object,
        )
        messages.success(
            self.request,
            f"Staff member {self.object.full_name} ({self.object.staff_code}) was added.",
        )
        return response


class StaffUpdateView(StaffPermissionMixin, UpdateView):
    model = Staff
    form_class = StaffForm
    permission_required = "staff.change_staff"
    template_name = "staff/staff_form.html"

    def get_queryset(self):
        return self.scope_staff_queryset(
            Staff.objects.select_related("branch", "user")
        )

    def get_form_kwargs(self):
        return self.add_branch_scope_to_form_kwargs(super().get_form_kwargs())

    def form_valid(self, form):
        before = model_snapshot(Staff.objects.get(pk=self.object.pk))
        with transaction.atomic():
            self.object = form.save()
            if (
                self.object.status == Staff.Status.INACTIVE
                and self.object.user_id
                and self.object.user.is_active
            ):
                self.object.user.is_active = False
                self.object.user.save(update_fields=("is_active",))
        log_event(
            action="STAFF_UPDATE",
            obj=self.object,
            user=self.request.user,
            description=f"Updated staff member {self.object.staff_code}.",
            before_data=before,
            after_data=self.object,
        )
        messages.success(
            self.request,
            f"Staff member {self.object.full_name} was updated.",
        )
        return redirect(self.get_success_url())


class StaffToggleStatusView(StaffPermissionMixin, View):
    permission_required = "staff.change_staff"
    http_method_names = ("post",)

    def post(self, request, pk):
        try:
            current = self.scope_staff_queryset(
                Staff.objects.only("pk", "status")
            ).get(pk=pk)
        except Staff.DoesNotExist:
            raise Http404

        requested_status = request.POST.get("status", "").strip().upper()
        valid_statuses = {choice for choice, _label in Staff.Status.choices}
        if requested_status and requested_status not in valid_statuses:
            return HttpResponseBadRequest("Invalid staff status.")

        if requested_status:
            activate = requested_status == Staff.Status.ACTIVE
        else:
            activate = current.status != Staff.Status.ACTIVE

        staff_member = set_staff_active(
            staff_id=current.pk,
            active=activate,
            actor=request.user,
        )
        if activate:
            message = f"{staff_member.full_name} was reactivated."
            if staff_member.user_id and not staff_member.user.is_active:
                message += " The linked login account remains disabled."
            messages.success(request, message)
        else:
            messages.success(
                request,
                f"{staff_member.full_name} was deactivated. Any linked login account was disabled.",
            )

        next_url = request.POST.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            url=next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return HttpResponseRedirect(next_url)
        return redirect("staff:staff_detail", pk=staff_member.pk)
