from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path, re_path

from core.media import protected_media


admin.site.site_header = "Institute Management Administration"
admin.site.site_title = "Institute ERP Admin"
admin.site.index_title = "System administration"

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        LoginView.as_view(redirect_authenticated_user=True),
        name="login",
    ),
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path("students/", include("students.urls")),
    path("staff/", include("staff.urls")),
    path("academics/", include("academics.urls")),
    path("enrollments/", include("enrollments.urls")),
    path("attendance/", include("attendance.urls")),
    path("progress/", include("progress.urls")),
    path("fees/", include("fees.urls")),
    path("audit/", include("audit.urls")),
    path("reports/", include("reports.urls")),
    re_path(r"^media/(?P<path>.+)$", protected_media, name="protected_media"),
    path("", include("core.urls")),
]
