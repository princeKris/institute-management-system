from django.urls import path

from .views import (
    StaffCreateView,
    StaffDetailView,
    StaffListView,
    StaffToggleStatusView,
    StaffUpdateView,
)

app_name = "staff"

urlpatterns = [
    path("", StaffListView.as_view(), name="staff_list"),
    path("add/", StaffCreateView.as_view(), name="staff_create"),
    path("<int:pk>/", StaffDetailView.as_view(), name="staff_detail"),
    path("<int:pk>/edit/", StaffUpdateView.as_view(), name="staff_update"),
    path(
        "<int:pk>/toggle-status/",
        StaffToggleStatusView.as_view(),
        name="staff_toggle_status",
    ),
]
