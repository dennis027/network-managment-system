from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("plans", views.PlanViewSet, basename="plan")
router.register("platform/organizations", views.PlatformOrganizationViewSet, basename="platform-organization")
router.register("sla-policies", views.SlaPolicyViewSet, basename="sla-policy")
urlpatterns = router.urls
