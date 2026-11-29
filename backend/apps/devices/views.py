from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.audit.service import record
from apps.core.tenancy import TenantQuerysetMixin
from apps.organizations.models import Role

from .models import CredentialProfile, Device, DeviceEvent, DeviceGroup, Interface, MonitoringProfile, Site
from .serializers import (
    CredentialProfileSerializer,
    DeviceEventSerializer,
    DeviceGroupSerializer,
    DeviceSerializer,
    InterfaceSerializer,
    MonitoringProfileSerializer,
    SiteSerializer,
)
from .services import sync_poll_states


class PollNowThrottle(UserRateThrottle):
    scope = "poll_now"


class AuditedModelViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    audit_prefix = None

    def perform_create(self, serializer):
        obj = serializer.save(organization=self.request.organization)
        record(f"{self.audit_prefix}.created", request=self.request, target=obj)

    def perform_update(self, serializer):
        obj = serializer.save()
        changed = sorted(k for k in self.request.data.keys() if k != "secret")
        if "secret" in self.request.data:
            changed.append("secret(updated)")
        record(f"{self.audit_prefix}.updated", request=self.request, target=obj, metadata={"fields": changed})

    def perform_destroy(self, instance):
        record(f"{self.audit_prefix}.deleted", request=self.request, target=instance)
        instance.delete()

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response({"detail": "In use by one or more devices"}, status=status.HTTP_409_CONFLICT)


class SiteViewSet(AuditedModelViewSet):
    queryset = Site.objects.all()
    serializer_class = SiteSerializer
    audit_prefix = "site"
    search_fields = ["name", "address"]


class DeviceGroupViewSet(AuditedModelViewSet):
    queryset = DeviceGroup.objects.all()
    serializer_class = DeviceGroupSerializer
    audit_prefix = "group"
    search_fields = ["name"]


class CredentialProfileViewSet(AuditedModelViewSet):
    queryset = CredentialProfile.objects.all()
    serializer_class = CredentialProfileSerializer
    audit_prefix = "credential"
    read_role = Role.ADMIN  # even the list (names/options) is admin-only
    filterset_fields = ["kind"]
    search_fields = ["name"]


class MonitoringProfileViewSet(AuditedModelViewSet):
    queryset = MonitoringProfile.objects.all()
    serializer_class = MonitoringProfileSerializer
    audit_prefix = "monitoring_profile"

    def _make_default_exclusive(self, profile):
        if profile.is_default:
            MonitoringProfile.objects.filter(organization=profile.organization, is_default=True).exclude(pk=profile.pk).update(is_default=False)

    @transaction.atomic
    def perform_create(self, serializer):
        super().perform_create(serializer)
        self._make_default_exclusive(serializer.instance)

    @transaction.atomic
    def perform_update(self, serializer):
        super().perform_update(serializer)
        self._make_default_exclusive(serializer.instance)
        for device in serializer.instance.devices.select_related("monitoring_profile"):
            sync_poll_states(device)


class DeviceViewSet(AuditedModelViewSet):
    queryset = Device.objects.select_related("site", "monitoring_profile").prefetch_related("groups")
    serializer_class = DeviceSerializer
    audit_prefix = "device"
    device_lookup = "pk"
    filterset_fields = ["status", "vendor", "device_type", "site", "groups", "monitoring_enabled"]
    search_fields = ["name", "management_ip", "hostname", "model", "serial_number"]
    ordering_fields = ["name", "status", "last_seen_at", "management_ip"]
    action_roles = {"poll_now": Role.OPERATOR}

    def perform_create(self, serializer):
        device = serializer.save(organization=self.request.organization)
        record("device.created", request=self.request, target=device, metadata={"ip": device.management_ip})

    @action(detail=True, methods=["post"], url_path="poll-now", throttle_classes=[PollNowThrottle])
    def poll_now(self, request, pk=None):
        """Make every enabled collector for this device due immediately."""
        device = self.get_object()
        if not device.monitoring_enabled:
            return Response({"detail": "Monitoring is paused for this device"}, status=status.HTTP_409_CONFLICT)
        updated = device.poll_states.filter(enabled=True).update(next_due=timezone.now())
        from apps.monitoring.scheduler import dispatch_device_now

        dispatch_device_now(device)
        record("device.poll_now", request=request, target=device)
        return Response({"scheduled_collectors": updated}, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["get"])
    def interfaces(self, request, pk=None):
        device = self.get_object()
        return Response(InterfaceSerializer(device.interfaces.all(), many=True).data)

    @action(detail=True, methods=["get"])
    def events(self, request, pk=None):
        device = self.get_object()
        page = self.paginate_queryset(device.events.select_related("interface", "device"))
        return self.get_paginated_response(DeviceEventSerializer(page, many=True).data)

    @action(detail=True, methods=["get"], url_path="poll-state")
    def poll_state(self, request, pk=None):
        device = self.get_object()
        return Response(
            [
                {
                    "collector": ps.collector,
                    "enabled": ps.enabled,
                    "next_due": ps.next_due,
                    "last_success_at": ps.last_success_at,
                    "last_error": ps.last_error,
                    "consecutive_failures": ps.consecutive_failures,
                    "last_duration_ms": ps.last_duration_ms,
                }
                for ps in device.poll_states.all()
            ]
        )


class InterfaceViewSet(TenantQuerysetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = Interface.objects.select_related("device")
    serializer_class = InterfaceSerializer
    write_role = Role.OPERATOR
    device_lookup = "device"
    filterset_fields = ["device", "oper_up", "monitored", "is_uplink", "if_type"]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "in_bps", "out_bps", "utilization_pct"]


class DeviceEventViewSet(TenantQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = DeviceEvent.objects.select_related("device", "interface")
    serializer_class = DeviceEventSerializer
    filterset_fields = {"device": ["exact"], "kind": ["exact", "in"], "severity": ["exact"]}
    device_lookup = "device"
