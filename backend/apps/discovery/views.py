from django.conf import settings
from django.db import transaction
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.audit.service import record
from apps.core import netscope
from apps.core.tenancy import TenantQuerysetMixin
from apps.devices.models import CredentialProfile, Device, DeviceEvent
from apps.devices.serializers import DeviceSerializer, OrgScopedPrimaryKeyRelatedField
from apps.devices.services import add_event
from apps.organizations.models import Role

from .models import DiscoveredHost, DiscoveryJob
from .tasks import run_job


class DiscoveryJobSerializer(serializers.ModelSerializer):
    snmp_credential = OrgScopedPrimaryKeyRelatedField(queryset=CredentialProfile.objects.all(), required=False, allow_null=True)

    class Meta:
        model = DiscoveryJob
        fields = ["id", "cidr", "snmp_credential", "status", "error", "hosts_total", "hosts_alive", "hosts_snmp",
                  "started_at", "finished_at", "created_at"]
        read_only_fields = [f for f in fields if f not in ("cidr", "snmp_credential")]

    def validate_cidr(self, value):
        org = self.context["organization"]
        cidrs = list(org.authorised_networks.filter(allow_discovery=True).values_list("cidr", flat=True))
        try:
            return str(netscope.assert_network_in_scope(value, cidrs, settings.DISCOVERY_MAX_HOSTS))
        except netscope.ScopeError as exc:
            raise serializers.ValidationError(str(exc))

    def validate_snmp_credential(self, value):
        if value is not None and not value.is_snmp:
            raise serializers.ValidationError("Must be an SNMP credential profile")
        return value

    def validate(self, attrs):
        org = self.context["organization"]
        if DiscoveryJob.objects.filter(organization=org, status__in=[DiscoveryJob.Status.QUEUED, DiscoveryJob.Status.RUNNING]).exists():
            raise serializers.ValidationError("A discovery job is already running for this organization")
        return attrs


class DiscoveredHostSerializer(serializers.ModelSerializer):
    class Meta:
        model = DiscoveredHost
        fields = ["id", "job", "ip_address", "alive", "rtt_ms", "snmp_responded", "sys_name", "sys_description",
                  "sys_object_id", "vendor", "model", "device"]


class AdoptSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    device_type = serializers.ChoiceField(choices=Device.Type.choices, default=Device.Type.ROUTER)
    snmp_credential = serializers.IntegerField(required=False, allow_null=True)
    routeros_credential = serializers.IntegerField(required=False, allow_null=True)
    monitoring_profile = serializers.IntegerField(required=False)
    site = serializers.IntegerField(required=False, allow_null=True)


class DiscoveryJobViewSet(TenantQuerysetMixin, mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = DiscoveryJob.objects.all()
    serializer_class = DiscoveryJobSerializer
    write_role = Role.ADMIN

    def perform_create(self, serializer):
        job = serializer.save(organization=self.request.organization, created_by=self.request.user)
        record("discovery.started", request=self.request, target=job, metadata={"cidr": job.cidr})
        transaction.on_commit(lambda: run_job.delay(job.pk))

    @action(detail=True, methods=["get"])
    def hosts(self, request, pk=None):
        job = self.get_object()
        return Response(DiscoveredHostSerializer(job.hosts.all(), many=True).data)


class DiscoveredHostViewSet(TenantQuerysetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = DiscoveredHost.objects.all()
    serializer_class = DiscoveredHostSerializer
    filterset_fields = ["job", "snmp_responded", "vendor"]
    action_roles = {"adopt": Role.ADMIN}

    @action(detail=True, methods=["post"])
    def adopt(self, request, pk=None):
        """Register a discovered host as a monitored device (same validation as manual registration)."""
        host = self.get_object()
        if host.device_id:
            return Response({"detail": "Already adopted", "device": str(host.device_id)}, status=status.HTTP_409_CONFLICT)
        extra = AdoptSerializer(data=request.data)
        extra.is_valid(raise_exception=True)
        payload = {
            "name": extra.validated_data.get("name") or host.sys_name or host.ip_address,
            "management_ip": host.ip_address,
            "device_type": extra.validated_data["device_type"],
            "vendor": host.vendor if host.vendor in Device.Vendor.values else Device.Vendor.UNKNOWN,
            "model": host.model,
            "snmp_credential": extra.validated_data.get("snmp_credential", host.job.snmp_credential_id),
        }
        for key in ("routeros_credential", "monitoring_profile", "site"):
            if extra.validated_data.get(key) is not None:
                payload[key] = extra.validated_data[key]
        s = DeviceSerializer(data=payload, context={"request": request, "organization": request.organization})
        s.is_valid(raise_exception=True)
        device = s.save(organization=request.organization)
        host.device = device
        host.save(update_fields=["device"])
        add_event(device, DeviceEvent.Kind.DISCOVERED, f"{device.name} adopted from discovery of {host.job.cidr}")
        record("device.created", request=request, target=device, metadata={"ip": device.management_ip, "via": "discovery"})
        return Response(DeviceSerializer(device, context={"organization": request.organization}).data, status=status.HTTP_201_CREATED)
