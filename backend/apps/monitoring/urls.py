from django.urls import path

from . import views

urlpatterns = [
    path("metrics/", views.MetricsView.as_view(), name="metrics"),
    path("dashboard/summary/", views.DashboardSummaryView.as_view(), name="dashboard-summary"),
    path("realtime/ticket/", views.RealtimeTicketView.as_view(), name="realtime-ticket"),
    path("health/", views.HealthView.as_view(), name="health"),
    path("health/workers/", views.WorkerHealthView.as_view(), name="health-workers"),
]
