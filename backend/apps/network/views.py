from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.service import record
from apps.core.tenancy import OrgPermission, TenantQuerysetMixin
from apps.devices.models import Device
from apps.devices.serializers import OrgScopedPrimaryKeyRelatedField
from apps.organizations.models import Role

from . import topology
from .models import DhcpLease, KnownMac, ManualLink, Neighbor, PPPSession, RouterState, TopologyLayout, WirelessClient


def simple_serializer(model_cls, extra_fields=(), read_only=True):
    meta = type("Meta", (), {"model": model_cls, "exclude": ["organization"], "read_only_fields": ["id", "created_at", "updated_at"]})
    attrs = {"Meta": meta}
    if "device_name" in extra_fields:
        attrs["device_name"] = serializers.CharField(source="device.name", read_only=True)
    return type(f"{model_cls.__name__}Serializer", (serializers.ModelSerializer,), attrs)


class ReadOnlyTenantViewSet(TenantQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    pass


class PPPSessionViewSet(ReadOnlyTenantViewSet):
    device_lookup = "device"
    queryset = PPPSession.objects.select_related("device")
    serializer_class = simple_serializer(PPPSession, ["device_name"])
    filterset_fields = ["device", "service", "active"]
    search_fields = ["name", "address", "caller_id"]
    ordering_fields = ["started_at", "name", "ended_at"]


class WirelessClientViewSet(ReadOnlyTenantViewSet):
    device_lookup = "device"
    queryset = WirelessClient.objects.select_related("device")
    serializer_class = simple_serializer(WirelessClient, ["device_name"])
    filterset_fields = ["device", "active", "interface"]
    search_fields = ["mac_address"]
    ordering_fields = ["signal_dbm", "last_seen"]


class DhcpLeaseViewSet(ReadOnlyTenantViewSet):
    device_lookup = "device"
    queryset = DhcpLease.objects.select_related("device")
    serializer_class = simple_serializer(DhcpLease, ["device_name"])
    filterset_fields = ["device", "status"]
    search_fields = ["address", "mac_address", "hostname"]


class KnownMacViewSet(TenantQuerysetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = KnownMac.objects.select_related("seen_on")
    serializer_class = simple_serializer(KnownMac)
    write_role = Role.OPERATOR
    filterset_fields = ["trusted", "source", "seen_on"]
    search_fields = ["mac_address", "ip_address", "hostname"]
    ordering_fields = ["first_seen", "last_seen"]

    def get_serializer(self, *args, **kwargs):
        s = super().get_serializer(*args, **kwargs)
        if self.action in ("update", "partial_update"):
            for name, field in s.fields.items():
                field.read_only = name != "trusted"
        return s

    def perform_update(self, serializer):
        obj = serializer.save()
        record("mac.trust_changed", request=self.request, target=obj, metadata={"mac": obj.mac_address, "trusted": obj.trusted})


class NeighborViewSet(ReadOnlyTenantViewSet):
    queryset = Neighbor.objects.select_related("device", "remote_device")
    serializer_class = simple_serializer(Neighbor, ["device_name"])
    filterset_fields = ["device", "protocol", "remote_device"]


class ManualLinkSerializer(serializers.ModelSerializer):
    a_device = OrgScopedPrimaryKeyRelatedField(queryset=Device.objects.all())
    b_device = OrgScopedPrimaryKeyRelatedField(queryset=Device.objects.all())

    class Meta:
        model = ManualLink
        exclude = ["organization"]

    def validate(self, attrs):
        if attrs.get("a_device") == attrs.get("b_device"):
            raise serializers.ValidationError("A link needs two different devices")
        return attrs


class ManualLinkViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = ManualLink.objects.all()
    serializer_class = ManualLinkSerializer
    write_role = Role.OPERATOR


class RouterStateViewSet(ReadOnlyTenantViewSet):
    queryset = RouterState.objects.select_related("device")
    serializer_class = simple_serializer(RouterState, ["device_name"])
    filterset_fields = ["device"]


class TopologyView(APIView):
    permission_classes = [OrgPermission]
    customer_ok = True

    def get(self, request):
        from apps.core.tenancy import allowed_device_ids

        graph = topology.build(request.organization, allowed_device_ids(request))
        layout = TopologyLayout.objects.filter(organization=request.organization, name=request.query_params.get("layout", "default")).first()
        graph["positions"] = layout.positions if layout else {}
        return Response(graph)

    def put(self, request):
        """Save node positions: {"positions": {device_id: {"x": .., "y": ..}}}."""
        from apps.core.tenancy import allowed_device_ids

        if not request._membership.has_role(Role.OPERATOR) or allowed_device_ids(request) is not None:
            return Response({"detail": "Operator role required"}, status=status.HTTP_403_FORBIDDEN)
        positions = request.data.get("positions")
        if not isinstance(positions, dict) or len(positions) > 10000:
            return Response({"detail": "positions must be an object"}, status=status.HTTP_400_BAD_REQUEST)
        clean = {}
        for k, v in positions.items():
            try:
                clean[str(k)[:36]] = {"x": float(v["x"]), "y": float(v["y"])}
            except (TypeError, KeyError, ValueError):
                continue
        layout, _ = TopologyLayout.objects.update_or_create(
            organization=request.organization, name=request.query_params.get("layout", "default")[:64], defaults={"positions": clean}
        )
        return Response({"saved": len(clean)})
