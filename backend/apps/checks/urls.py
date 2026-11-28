from rest_framework.routers import DefaultRouter

from .views import ServiceCheckViewSet

router = DefaultRouter()
router.register("service-checks", ServiceCheckViewSet, basename="service-check")
urlpatterns = router.urls
