from django.urls import path

from . import views


app_name = "progress"

urlpatterns = [
    path("", views.ProgressListView.as_view(), name="progress_list"),
    path("<int:pk>/", views.ProgressDetailView.as_view(), name="progress_detail"),
    path(
        "<int:pk>/completion-review/",
        views.CompletionReviewView.as_view(),
        name="completion_review",
    ),
    path(
        "<int:enrollment_pk>/topics/<int:topic_pk>/update/",
        views.TopicProgressUpdateView.as_view(),
        name="topic_update",
    ),
]
