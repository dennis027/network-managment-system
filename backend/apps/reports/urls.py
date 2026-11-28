from rest_framework.routers import DefaultRouter

from .views import ReportViewSet, ScheduleViewSet

router = DefaultRouter()
router.register("reports", ReportViewSet, basename="report")
router.register("report-schedules", ScheduleViewSet, basename="report-schedule")
urlpatterns = router.urls
