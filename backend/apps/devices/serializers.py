from django.db import transaction
from rest_framework import serializers

from apps.core import netscope

from . import credentials
from .models import CredentialProfile, Device, DeviceEvent, DeviceGroup, Interface, MonitoringProfile, Site


class OrgScopedPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    """Only objects of the active organisation can be referenced (no cross-tenant linking)."""

    def get_queryset(self):
        qs = super().get_queryset()
        org = self.context.get("organization")
        return qs.filter(organization=org) if org is not None else qs.none()


class SiteSerializer(serializers.ModelSerializer):
    device_count = serializers.IntegerField(source="devices.count", read_only=True)

    class Meta:
        model = Site
        fields = ["id", "name", "address", "latitude", "longitude", "notes", "device_count", "created_at"]


class DeviceGroupSerializer(serializers.ModelSerializer):
    device_count = serializers.IntegerField(source="devices.count", read_only=True)

    class Meta:
        model = DeviceGroup
        fields = ["id", "name", "description", "device_count", "created_at"]


class CredentialProfileSerializer(serializers.ModelSerializer):
    """`secret` is write-only. Responses show only which secret fields are set."""

    secret = serializers.DictField(write_only=True, required=False)
    secret_fields_set = serializers.SerializerMethodField()
    security_warnings = serializers.SerializerMethodField()
    device_count = serializers.SerializerMethodField()

    class Meta:
        model = CredentialProfile
        fields = [
            "id", "name", "kind", "options", "secret", "secret_fields_set", "security_warnings",
            "device_count", "last_used_at", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "secret_fields_set", "security_warnings", "device_count", "last_used_at", "created_at", "updated_at"]

    def get_secret_fields_set(self, obj):
        return sorted(k for k, v in (obj.secret or {}).items() if v)

    def get_security_warnings(self, obj):
        return credentials.security_warnings(obj.kind, obj.options)

    def get_device_count(self, obj):
        return obj.snmp_devices.count() + obj.routeros_devices.count()

    def validate(self, attrs):
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        if self.instance is not None and "kind" in attrs and attrs["kind"] != self.instance.kind:
            raise serializers.ValidationError({"kind": "Kind cannot be changed; create a new profile"})
        incoming_secret = attrs.pop("secret", None) or {}
        existing_secret = self.instance.secret if self.instance is not None else {}
        merged = credentials.merge_secret(existing_secret, incoming_secret)
        options = attrs.get("options", self.instance.options if self.instance is not None else {})
        attrs["options"], attrs["secret"] = credentials.validate(kind, options, merged)
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["options"] = {k: v for k, v in (instance.options or {}).items() if k != "ca_pem"}
        data["options"]["ca_pem_set"] = bool((instance.options or {}).get("ca_pem"))
        return data


class MonitoringProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = MonitoringProfile
        exclude = ["organization"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        from django.conf import settings

        for collector, minimum in settings.MIN_POLL_INTERVALS.items():
            key = f"{collector}_interval"
            if key in attrs and attrs[key] < minimum:
                raise serializers.ValidationError({key: f"Minimum is {minimum} seconds (protects devices from over-polling)"})
        if "organization" in self.context:
            from apps.billing.limits import check_poll_interval

            check_poll_interval(self.context["organization"], attrs)
        return attrs


class InterfaceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Interface
        fields = [
            "id", "device", "name", "if_index", "description", "if_type", "mac_address", "speed_bps",
            "admin_up", "oper_up", "last_change_at", "monitored", "is_uplink", "counter_bits", "in_bps", "out_bps",
            "utilization_pct", "updated_at",
        ]
        read_only_fields = [f for f in fields if f not in ("monitored", "is_uplink")]


class DeviceEventSerializer(serializers.ModelSerializer):
    device_name = serializers.CharField(source="device.name", read_only=True)
    interface_name = serializers.CharField(source="interface.name", read_only=True, default=None)

    class Meta:
        model = DeviceEvent
        fields = ["id", "device", "device_name", "interface", "interface_name", "kind", "severity", "message", "data", "created_at"]


class DeviceSerializer(serializers.ModelSerializer):
    site = OrgScopedPrimaryKeyRelatedField(queryset=Site.objects.all(), required=False, allow_null=True)
    groups = OrgScopedPrimaryKeyRelatedField(queryset=DeviceGroup.objects.all(), many=True, required=False)
    monitoring_profile = OrgScopedPrimaryKeyRelatedField(queryset=MonitoringProfile.objects.all(), required=False)
    snmp_credential = OrgScopedPrimaryKeyRelatedField(queryset=CredentialProfile.objects.all(), required=False, allow_null=True)
    routeros_credential = OrgScopedPrimaryKeyRelatedField(queryset=CredentialProfile.objects.all(), required=False, allow_null=True)
    ssh_credential = OrgScopedPrimaryKeyRelatedField(queryset=CredentialProfile.objects.all(), required=False, allow_null=True)
    site_name = serializers.CharField(source="site.name", read_only=True, default=None)

    class Meta:
        model = Device
        fields = [
            "id", "name", "management_ip", "hostname", "device_type", "vendor", "model", "serial_number",
            "os_version", "mac_address", "sys_object_id", "sys_description", "site", "site_name", "groups",
            "tags", "metadata", "monitoring_profile", "snmp_credential", "routeros_credential", "ssh_credential",
            "ssh_host_key_sha256", "flow_enabled", "flow_sampling_rate", "sys_name", "monitoring_enabled", "status", "status_reasons", "status_changed_at", "last_seen_at",
            "uptime_seconds", "last_boot_at", "latest", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "sys_object_id", "sys_description", "sys_name", "ssh_host_key_sha256", "status", "status_reasons", "status_changed_at",
            "last_seen_at", "uptime_seconds", "last_boot_at", "latest", "created_at", "updated_at",
        ]

    def validate_management_ip(self, value):
        org = self.context["organization"]
        try:
            ip = netscope.assert_ip_in_scope(value, org.authorised_cidrs())
        except netscope.ScopeError as exc:
            raise serializers.ValidationError(str(exc))
        qs = Device.objects.filter(organization=org, management_ip=str(ip))
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A device with this IP already exists in this organization")
        return str(ip)

    def validate_tags(self, value):
        if not isinstance(value, list) or not all(isinstance(t, str) and 0 < len(t) <= 40 for t in value) or len(value) > 30:
            raise serializers.ValidationError("A list of up to 30 strings (max 40 chars each)")
        return sorted(set(value))

    def validate_metadata(self, value):
        if not isinstance(value, dict) or len(str(value)) > 4000:
            raise serializers.ValidationError("An object under 4 KB")
        return value

    def validate(self, attrs):
        org = self.context["organization"]
        snmp = attrs.get("snmp_credential", getattr(self.instance, "snmp_credential", None))
        ros = attrs.get("routeros_credential", getattr(self.instance, "routeros_credential", None))
        if snmp is not None and not snmp.is_snmp:
            raise serializers.ValidationError({"snmp_credential": "Must be an SNMP credential profile"})
        if ros is not None and ros.kind != CredentialProfile.Kind.ROUTEROS:
            raise serializers.ValidationError({"routeros_credential": "Must be a RouterOS credential profile"})
        from apps.billing.limits import require_feature

        if attrs.get("flow_enabled"):
            require_feature(org, "flows")
        if attrs.get("ssh_credential"):
            require_feature(org, "config_backups")
        ssh = attrs.get("ssh_credential", getattr(self.instance, "ssh_credential", None))
        if ssh is not None and ssh.kind != CredentialProfile.Kind.SSH:
            raise serializers.ValidationError({"ssh_credential": "Must be an SSH credential profile"})
        org = self.context["organization"]
        if self.instance is None:
            from apps.billing.limits import check_device_quota

            check_device_quota(org)
            if not attrs.get("monitoring_profile"):
                attrs["monitoring_profile"] = (
                    MonitoringProfile.objects.filter(organization=org, is_default=True).first()
                    or MonitoringProfile.create_default(org)
                )
            if ros is not None and attrs.get("vendor", Device.Vendor.UNKNOWN) == Device.Vendor.UNKNOWN:
                attrs["vendor"] = Device.Vendor.MIKROTIK
        return attrs

    @transaction.atomic
    def create(self, validated):
        from .services import sync_poll_states

        device = super().create(validated)
        sync_poll_states(device)
        return device

    @transaction.atomic
    def update(self, instance, validated):
        from .services import sync_poll_states

        device = super().update(instance, validated)
        sync_poll_states(device)
        return device
