from rest_framework.routers import DefaultRouter

from .views import ConfigBackupViewSet

router = DefaultRouter()
router.register("config-backups", ConfigBackupViewSet, basename="config-backup")
urlpatterns = router.urls
