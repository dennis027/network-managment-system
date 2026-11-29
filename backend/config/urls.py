from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/", include("apps.organizations.urls")),
    path("api/", include("apps.audit.urls")),
    path("api/", include("apps.devices.urls")),
    path("api/", include("apps.monitoring.urls")),
    path("api/", include("apps.discovery.urls")),
    path("api/", include("apps.network.urls")),
    path("api/", include("apps.configs.urls")),
    path("api/", include("apps.checks.urls")),
    path("api/", include("apps.flows.urls")),
    path("api/", include("apps.alerts.urls")),
    path("api/", include("apps.reports.urls")),
    path("api/", include("apps.billing.urls")),
    path("api/", include("apps.designer.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]
