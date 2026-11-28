from django.http import HttpResponse
from rest_framework import serializers, viewsets
from rest_framework.decorators import action

from apps.audit.service import record
from apps.core.tenancy import TenantQuerysetMixin
from apps.organizations.models import Role

from .models import ConfigBackup


class ConfigBackupSerializer(serializers.ModelSerializer):
    device_name = serializers.CharField(source="device.name", read_only=True)

    class Meta:
        model = ConfigBackup
        fields = ["id", "device", "device_name", "command", "sha256", "size", "changed", "lines_added", "lines_removed", "created_at", "updated_at"]


class ConfigBackupDetailSerializer(ConfigBackupSerializer):
    class Meta(ConfigBackupSerializer.Meta):
        fields = ConfigBackupSerializer.Meta.fields + ["content", "diff"]


class ConfigBackupViewSet(TenantQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Configuration snapshots. Content is admin-only: even with sensitive values hidden, configs reveal topology."""

    queryset = ConfigBackup.objects.select_related("device")
    read_role = Role.ADMIN
    filterset_fields = ["device", "changed"]

    def get_serializer_class(self):
        return ConfigBackupDetailSerializer if self.action == "retrieve" else ConfigBackupSerializer

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        b = self.get_object()
        record("config.downloaded", request=request, target=b.device, metadata={"backup": b.pk})
        resp = HttpResponse(b.content, content_type="text/plain; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{b.device.name}-{b.created_at:%Y%m%d-%H%M}.rsc"'
        return resp
