from rest_framework.routers import DefaultRouter

from .views import NetworkDesignViewSet

router = DefaultRouter()
router.register("designs", NetworkDesignViewSet, basename="design")
urlpatterns = router.urls
