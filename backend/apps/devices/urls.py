from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("sites", views.SiteViewSet, basename="site")
router.register("device-groups", views.DeviceGroupViewSet, basename="device-group")
router.register("credentials", views.CredentialProfileViewSet, basename="credential")
router.register("monitoring-profiles", views.MonitoringProfileViewSet, basename="monitoring-profile")
router.register("devices", views.DeviceViewSet, basename="device")
router.register("interfaces", views.InterfaceViewSet, basename="interface")
router.register("events", views.DeviceEventViewSet, basename="event")
urlpatterns = router.urls
