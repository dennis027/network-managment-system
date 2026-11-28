from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("notification-channels", views.ChannelViewSet, basename="notification-channel")
router.register("alert-rules", views.RuleViewSet, basename="alert-rule")
router.register("incidents", views.IncidentViewSet, basename="incident")
router.register("maintenance-windows", views.MaintenanceViewSet, basename="maintenance-window")
router.register("notifications", views.NotificationLogViewSet, basename="notification")
router.register("inbox", views.InboxViewSet, basename="inbox")
urlpatterns = router.urls
