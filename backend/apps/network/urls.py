from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("ppp-sessions", views.PPPSessionViewSet, basename="ppp-session")
router.register("wireless-clients", views.WirelessClientViewSet, basename="wireless-client")
router.register("dhcp-leases", views.DhcpLeaseViewSet, basename="dhcp-lease")
router.register("known-macs", views.KnownMacViewSet, basename="known-mac")
router.register("neighbors", views.NeighborViewSet, basename="neighbor")
router.register("manual-links", views.ManualLinkViewSet, basename="manual-link")
router.register("router-states", views.RouterStateViewSet, basename="router-state")
urlpatterns = [path("topology/", views.TopologyView.as_view(), name="topology")] + router.urls
