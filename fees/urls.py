from django.urls import path

from . import views


app_name = "fees"

urlpatterns = [
    path("", views.FeeAccountListView.as_view(), name="account_list"),
    path("collect/", views.CollectPaymentSearchView.as_view(), name="collect"),
    path("outstanding/", views.OutstandingFeeListView.as_view(), name="outstanding"),
    path(
        "reports/collections/",
        views.CollectionReportView.as_view(),
        name="collection_report",
    ),
    path("payments/", views.PaymentHistoryView.as_view(), name="payment_list"),
    path(
        "payments/<int:pk>/receipt/",
        views.PaymentReceiptView.as_view(),
        name="payment_receipt",
    ),
    path(
        "payments/<int:pk>/void/",
        views.PaymentVoidView.as_view(),
        name="payment_void",
    ),
    path(
        "accounts/<int:account_pk>/payments/add/",
        views.PaymentCreateView.as_view(),
        name="payment_create",
    ),
    path(
        "accounts/<int:pk>/installments/",
        views.InstallmentPlanView.as_view(),
        name="installment_plan",
    ),
    path(
        "accounts/<int:pk>/",
        views.FeeAccountDetailView.as_view(),
        name="account_detail",
    ),
]
