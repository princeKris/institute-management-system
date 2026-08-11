from django.urls import path

from . import views


app_name = "attendance"

urlpatterns = [
    path("", views.AttendanceTodayView.as_view(), name="attendance_today"),
    path(
        "history/",
        views.AttendanceHistoryView.as_view(),
        name="attendance_history",
    ),
    path(
        "records/<int:pk>/",
        views.AttendanceDetailView.as_view(),
        name="attendance_detail",
    ),
    path(
        "records/<int:pk>/correct/",
        views.AttendanceCorrectionView.as_view(),
        name="attendance_correct",
    ),
    path(
        "records/<int:record_pk>/topics/add/",
        views.AttendanceTopicAddView.as_view(),
        name="attendance_topic_add",
    ),
    path(
        "enrollments/<int:enrollment_pk>/check-in/",
        views.AttendanceCheckInView.as_view(),
        name="attendance_check_in",
    ),
    path(
        "enrollments/<int:enrollment_pk>/mark-status/",
        views.AttendanceMarkStatusView.as_view(),
        name="attendance_mark_status",
    ),
    path(
        "segments/<int:pk>/check-out/",
        views.AttendanceCheckOutView.as_view(),
        name="attendance_check_out",
    ),
    path(
        "segments/<int:pk>/correct/",
        views.AttendanceSegmentCorrectionView.as_view(),
        name="attendance_segment_correct",
    ),
]
