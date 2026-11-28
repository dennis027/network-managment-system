from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.tenancy import TenantQuerysetMixin
from apps.devices.models import Device
from apps.devices.serializers import OrgScopedPrimaryKeyRelatedField
from apps.organizations.models import Role

from .models import ServiceCheck
from .tasks import run_check


class ServiceCheckSerializer(serializers.ModelSerializer):
    device = OrgScopedPrimaryKeyRelatedField(queryset=Device.objects.all(), required=False, allow_null=True)

    class Meta:
        model = ServiceCheck
        exclude = ["organization", "next_due"]
        read_only_fields = ["last_checked_at", "last_ok", "last_latency_ms", "last_error", "consecutive_failures", "tls_days_left", "created_at", "updated_at"]

    def validate(self, attrs):
        from apps.billing.limits import require_feature

        require_feature(self.context["organization"], "service_checks")
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        if kind == ServiceCheck.Kind.TCP and not attrs.get("port", getattr(self.instance, "port", None)):
            raise serializers.ValidationError({"port": "Required for TCP checks"})
        if kind == ServiceCheck.Kind.DNS and not attrs.get("dns_query", getattr(self.instance, "dns_query", "")):
            raise serializers.ValidationError({"dns_query": "Name to resolve is required for DNS checks"})
        target = attrs.get("target", getattr(self.instance, "target", ""))
        if any(c in target for c in "/ @?#"):
            raise serializers.ValidationError({"target": "Give a bare hostname or IP (no scheme, path or credentials)"})
        return attrs


class ServiceCheckViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = ServiceCheck.objects.select_related("device")
    serializer_class = ServiceCheckSerializer
    filterset_fields = ["kind", "device", "enabled", "last_ok"]
    device_lookup = "device"
    search_fields = ["name", "target"]
    action_roles = {"run": Role.OPERATOR}

    @action(detail=True, methods=["post"])
    def run(self, request, pk=None):
        run_check.delay(self.get_object().pk)
        return Response({"queued": True}, status=202)

    @action(detail=True, methods=["get"])
    def results(self, request, pk=None):
        check = self.get_object()
        return Response([
            {"ts": r.ts, "ok": r.ok, "latency_ms": r.latency_ms, "detail": r.detail}
            for r in check.results.all()[: min(int(request.query_params.get("limit", 500)), 5000)]
        ])
