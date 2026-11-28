from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("discovery/jobs", views.DiscoveryJobViewSet, basename="discovery-job")
router.register("discovery/hosts", views.DiscoveredHostViewSet, basename="discovered-host")
urlpatterns = router.urls
