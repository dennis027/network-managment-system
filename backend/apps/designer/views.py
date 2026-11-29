import json

from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.tenancy import TenantQuerysetMixin
from apps.organizations.models import Role

from . import engine
from .models import NetworkDesign
from .samples import sample_design

MAX_BYTES = 1_000_000
MAX_NODES = 500
TYPES = {"router", "l3switch", "switch", "firewall", "ap", "server", "pc", "cloud"}


class DesignSerializer(serializers.ModelSerializer):
    node_count = serializers.SerializerMethodField()

    class Meta:
        model = NetworkDesign
        fields = ["id", "name", "description", "data", "node_count", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def get_node_count(self, obj):
        return len((obj.data or {}).get("nodes", []))

    def validate_data(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Must be an object with nodes and links")
        if len(json.dumps(data)) > MAX_BYTES:
            raise serializers.ValidationError("Design is larger than 1 MB")
        nodes, links = data.get("nodes", []), data.get("links", [])
        if not isinstance(nodes, list) or not isinstance(links, list):
            raise serializers.ValidationError("nodes and links must be lists")
        if len(nodes) > MAX_NODES:
            raise serializers.ValidationError(f"At most {MAX_NODES} devices per design")
        for n in nodes:
            if not isinstance(n, dict) or n.get("type") not in TYPES or not n.get("id"):
                raise serializers.ValidationError(f"Each device needs an id and a type in {sorted(TYPES)}")
        try:
            engine.Network(data)
        except engine.DesignError as exc:
            raise serializers.ValidationError(str(exc))
        return {"nodes": nodes, "links": links}


class SimulateSerializer(serializers.Serializer):
    src = serializers.CharField(max_length=64)
    dst = serializers.CharField(max_length=64)
    proto = serializers.ChoiceField(choices=["icmp", "tcp", "udp"], default="icmp")
    port = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=65535)
    data = serializers.JSONField(required=False, help_text="Unsaved design to simulate instead of the stored one")


class NetworkDesignViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    """What-if network designs. Simulation runs on the posted (possibly unsaved) design so the editor can test
    before saving."""

    queryset = NetworkDesign.objects.all()
    serializer_class = DesignSerializer
    write_role = Role.OPERATOR
    action_roles = {"simulate": Role.VIEWER, "matrix": Role.VIEWER, "check": Role.VIEWER}
    search_fields = ["name"]

    def perform_create(self, serializer):
        data = serializer.validated_data.get("data") or {}
        if self.request.data.get("template") == "sample":
            data = sample_design()
        serializer.save(organization=self.request.organization, created_by=self.request.user, data=data)

    def _design(self, request):
        data = request.data.get("data")
        if data is not None:
            s = DesignSerializer(data={"name": "x", "data": data})
            s.is_valid(raise_exception=True)
            return s.validated_data["data"]
        return self.get_object().data

    @action(detail=True, methods=["post"])
    def simulate(self, request, pk=None):
        s = SimulateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            result = engine.simulate(self._design(request), s.validated_data["src"], s.validated_data["dst"],
                                     s.validated_data["proto"], s.validated_data.get("port"))
        except engine.DesignError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result)

    @action(detail=True, methods=["post"])
    def matrix(self, request, pk=None):
        design = self._design(request)
        if sum(1 for n in design.get("nodes", []) if n.get("type") in engine.ENDPOINT_TYPES) > 40:
            return Response({"detail": "The reachability matrix supports up to 40 end hosts"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(engine.matrix(design))

    @action(detail=True, methods=["post"])
    def check(self, request, pk=None):
        return Response({"issues": engine.validate(self._design(request))})
