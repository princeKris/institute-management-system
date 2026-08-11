from django.urls import path

from . import views


app_name = "students"

urlpatterns = [
    path("", views.StudentListView.as_view(), name="student_list"),
    path("add/", views.StudentCreateView.as_view(), name="student_create"),
    path("categories/", views.CategoryListView.as_view(), name="category_list"),
    path(
        "categories/add/",
        views.CategoryCreateView.as_view(),
        name="category_create",
    ),
    path(
        "categories/<int:pk>/edit/",
        views.CategoryUpdateView.as_view(),
        name="category_update",
    ),
    path(
        "categories/<int:pk>/status/",
        views.CategoryToggleStatusView.as_view(),
        name="category_toggle_status",
    ),
    path("<int:pk>/", views.StudentDetailView.as_view(), name="student_detail"),
    path("<int:pk>/edit/", views.StudentUpdateView.as_view(), name="student_update"),
    path(
        "<int:pk>/status/",
        views.StudentToggleStatusView.as_view(),
        name="student_toggle_status",
    ),
]
