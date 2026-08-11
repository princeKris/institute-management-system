from django.urls import path

from . import views


app_name = "enrollments"

urlpatterns = [
    path("", views.EnrollmentListView.as_view(), name="enrollment_list"),
    path("add/", views.EnrollmentCreateView.as_view(), name="enrollment_create"),
    path("expected/", views.ExpectedSessionsView.as_view(), name="expected_today"),
    path(
        "templates/",
        views.ScheduleTemplateListView.as_view(),
        name="template_list",
    ),
    path(
        "templates/add/",
        views.ScheduleTemplateCreateView.as_view(),
        name="template_create",
    ),
    path(
        "templates/<int:pk>/edit/",
        views.ScheduleTemplateUpdateView.as_view(),
        name="template_update",
    ),
    path(
        "templates/<int:pk>/status/",
        views.ScheduleTemplateStatusView.as_view(),
        name="template_status",
    ),
    path(
        "templates/<int:template_pk>/rows/add/",
        views.ScheduleTemplateRowCreateView.as_view(),
        name="template_row_create",
    ),
    path(
        "template-rows/<int:pk>/edit/",
        views.ScheduleTemplateRowUpdateView.as_view(),
        name="template_row_update",
    ),
    path(
        "template-rows/<int:pk>/status/",
        views.ScheduleTemplateRowStatusView.as_view(),
        name="template_row_status",
    ),
    path(
        "<int:enrollment_pk>/schedules/add/",
        views.ScheduleCreateView.as_view(),
        name="schedule_create",
    ),
    path(
        "<int:enrollment_pk>/exceptions/add/",
        views.ExceptionCreateView.as_view(),
        name="exception_create",
    ),
    path(
        "<int:enrollment_pk>/schedules/apply-template/",
        views.ApplyScheduleTemplateView.as_view(),
        name="template_apply",
    ),
    path(
        "schedules/<int:pk>/edit/",
        views.ScheduleUpdateView.as_view(),
        name="schedule_update",
    ),
    path(
        "schedules/<int:pk>/status/",
        views.ScheduleStatusView.as_view(),
        name="schedule_status",
    ),
    path(
        "exceptions/<int:pk>/edit/",
        views.ExceptionUpdateView.as_view(),
        name="exception_update",
    ),
    path(
        "exceptions/<int:pk>/status/",
        views.ExceptionStatusView.as_view(),
        name="exception_status",
    ),
    path("<int:pk>/", views.EnrollmentDetailView.as_view(), name="enrollment_detail"),
    path(
        "<int:pk>/edit/",
        views.EnrollmentUpdateView.as_view(),
        name="enrollment_update",
    ),
    path(
        "<int:pk>/status/",
        views.EnrollmentStatusView.as_view(),
        name="enrollment_status",
    ),
]
