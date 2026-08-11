from django.urls import path

from . import views


app_name = "reports"

urlpatterns = [
    path("", views.ReportIndexView.as_view(), name="index"),
    path("students/", views.StudentReportView.as_view(), name="students"),
    path("attendance/", views.AttendanceReportView.as_view(), name="attendance"),
    path("progress/", views.ProgressReportView.as_view(), name="progress"),
    path("fees/", views.FeeReportView.as_view(), name="fees"),
]
