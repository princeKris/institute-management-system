import json

from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import Q
from django.utils.dateparse import parse_date
from django.views.generic import DetailView, ListView

from .models import AuditLog


class AuditPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    permission_required = "audit.view_auditlog"


class AuditLogListView(AuditPermissionMixin, ListView):
    model = AuditLog
    template_name = "audit/audit_list.html"
    context_object_name = "audit_logs"
    paginate_by = 30

    def get_queryset(self):
        queryset = AuditLog.objects.select_related("user")
        self.search_query = self.request.GET.get("q", "").strip()[:200]
        self.action_filter = self.request.GET.get("action", "").strip()
        self.object_type_filter = self.request.GET.get("object_type", "").strip()
        self.user_filter = self.request.GET.get("user", "").strip()
        self.date_from = self.request.GET.get("date_from", "").strip()
        self.date_to = self.request.GET.get("date_to", "").strip()

        if self.search_query:
            queryset = queryset.filter(
                Q(description__icontains=self.search_query)
                | Q(action__icontains=self.search_query)
                | Q(object_type__icontains=self.search_query)
                | Q(object_id__icontains=self.search_query)
                | Q(user__username__icontains=self.search_query)
                | Q(user__first_name__icontains=self.search_query)
                | Q(user__last_name__icontains=self.search_query)
            )
        if self.action_filter:
            queryset = queryset.filter(action=self.action_filter)
        if self.object_type_filter:
            queryset = queryset.filter(object_type=self.object_type_filter)
        if self.user_filter == "system":
            queryset = queryset.filter(user__isnull=True)
        elif self.user_filter.isdecimal():
            queryset = queryset.filter(user_id=int(self.user_filter))

        parsed_from = parse_date(self.date_from)
        parsed_to = parse_date(self.date_to)
        if parsed_from:
            queryset = queryset.filter(created_at__date__gte=parsed_from)
        else:
            self.date_from = ""
        if parsed_to:
            queryset = queryset.filter(created_at__date__lte=parsed_to)
        else:
            self.date_to = ""
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query_params = self.request.GET.copy()
        query_params.pop("page", None)
        user_model = get_user_model()
        context.update(
            {
                "search_query": self.search_query,
                "action_filter": self.action_filter,
                "object_type_filter": self.object_type_filter,
                "user_filter": self.user_filter,
                "date_from": self.date_from,
                "date_to": self.date_to,
                "action_options": AuditLog.objects.order_by("action")
                .values_list("action", flat=True)
                .distinct(),
                "object_type_options": AuditLog.objects.order_by("object_type")
                .values_list("object_type", flat=True)
                .distinct(),
                "user_options": user_model.objects.filter(
                    audit_events__isnull=False
                )
                .distinct()
                .order_by("username"),
                "filter_query": query_params.urlencode(),
            }
        )
        return context


class AuditLogDetailView(AuditPermissionMixin, DetailView):
    model = AuditLog
    template_name = "audit/audit_detail.html"
    context_object_name = "audit_log"

    def get_queryset(self):
        return AuditLog.objects.select_related("user")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["before_json"] = json.dumps(
            self.object.before_data,
            indent=2,
            ensure_ascii=False,
            sort_keys=True,
        )
        context["after_json"] = json.dumps(
            self.object.after_data,
            indent=2,
            ensure_ascii=False,
            sort_keys=True,
        )
        return context
