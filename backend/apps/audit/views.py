from rest_framework import serializers, viewsets

from apps.core.tenancy import TenantQuerysetMixin
from apps.organizations.models import Role

from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ["id", "actor_email", "action", "target_type", "target_id", "target_repr", "ip_address", "metadata", "created_at"]


class AuditLogViewSet(TenantQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.all()
    serializer_class = AuditLogSerializer
    read_role = Role.ADMIN
    filterset_fields = ["action", "target_type", "target_id"]
    search_fields = ["action", "actor_email", "target_repr"]
