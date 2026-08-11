from django.urls import path

from .views import (
    CourseCreateView,
    CourseDetailView,
    CourseListView,
    CourseToggleStatusView,
    CourseUpdateView,
    ModuleCreateView,
    ModuleToggleStatusView,
    ModuleUpdateView,
    TopicCreateView,
    TopicToggleStatusView,
    TopicUpdateView,
)

app_name = "academics"

urlpatterns = [
    path("", CourseListView.as_view(), name="course_list"),
    path("courses/add/", CourseCreateView.as_view(), name="course_create"),
    path("courses/<int:pk>/", CourseDetailView.as_view(), name="course_detail"),
    path("courses/<int:pk>/edit/", CourseUpdateView.as_view(), name="course_update"),
    path(
        "courses/<int:pk>/status/",
        CourseToggleStatusView.as_view(),
        name="course_toggle_status",
    ),
    path(
        "courses/<int:course_pk>/modules/add/",
        ModuleCreateView.as_view(),
        name="module_create",
    ),
    path(
        "courses/<int:course_pk>/modules/<int:pk>/edit/",
        ModuleUpdateView.as_view(),
        name="module_update",
    ),
    path(
        "courses/<int:course_pk>/modules/<int:pk>/status/",
        ModuleToggleStatusView.as_view(),
        name="module_toggle_status",
    ),
    path(
        "courses/<int:course_pk>/modules/<int:module_pk>/topics/add/",
        TopicCreateView.as_view(),
        name="topic_create",
    ),
    path(
        "courses/<int:course_pk>/modules/<int:module_pk>/topics/<int:pk>/edit/",
        TopicUpdateView.as_view(),
        name="topic_update",
    ),
    path(
        "courses/<int:course_pk>/modules/<int:module_pk>/topics/<int:pk>/status/",
        TopicToggleStatusView.as_view(),
        name="topic_toggle_status",
    ),
]
