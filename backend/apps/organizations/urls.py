from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("organizations", views.OrganizationViewSet, basename="organization")
router.register("members", views.MembershipViewSet, basename="member")
router.register("authorised-networks", views.AuthorisedNetworkViewSet, basename="authorised-network")
urlpatterns = router.urls
