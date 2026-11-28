import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.fields import EncryptedJSONField
from apps.core.models import TenantModel


class Site(TenantModel):
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=255, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_site_name")]

    def __str__(self):
        return self.name


class DeviceGroup(TenantModel):
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_group_name")]

    def __str__(self):
        return self.name


class CredentialProfile(TenantModel):
    """Reusable, encrypted access credentials. One profile can serve many devices (typical for ISPs).

    `options` holds non-secret settings (ports, protocols, TLS mode); `secret` holds everything secret
    and is Fernet-encrypted at rest. The API never returns `secret`.
    """

    class Kind(models.TextChoices):
        SNMP_V2C = "snmp_v2c", "SNMP v2c"
        SNMP_V3 = "snmp_v3", "SNMP v3"
        ROUTEROS = "routeros", "MikroTik RouterOS API"
        SSH = "ssh", "SSH (configuration backups)"

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    options = models.JSONField(default=dict, blank=True)
    secret = EncryptedJSONField(default=dict, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_credential_name")]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"

    @property
    def is_snmp(self):
        return self.kind in (self.Kind.SNMP_V2C, self.Kind.SNMP_V3)


class MonitoringProfile(TenantModel):
    """How often and how hard to poll, plus health thresholds."""

    name = models.CharField(max_length=120)
    is_default = models.BooleanField(default=False)

    icmp_enabled = models.BooleanField(default=True)
    icmp_interval = models.PositiveIntegerField(default=30, validators=[MinValueValidator(10)])
    snmp_enabled = models.BooleanField(default=True)
    snmp_interval = models.PositiveIntegerField(default=60, validators=[MinValueValidator(30)])
    routeros_enabled = models.BooleanField(default=True)
    routeros_interval = models.PositiveIntegerField(default=60, validators=[MinValueValidator(30)])

    down_after_failures = models.PositiveSmallIntegerField(default=3, validators=[MinValueValidator(1), MaxValueValidator(20)])
    loss_warning_pct = models.FloatField(default=10.0)
    latency_warning_ms = models.FloatField(default=150.0)
    cpu_warning_pct = models.FloatField(default=85.0)
    memory_warning_pct = models.FloatField(default=90.0)
    disk_warning_pct = models.FloatField(default=90.0)
    temperature_warning_c = models.FloatField(default=70.0)
    interface_util_warning_pct = models.FloatField(default=90.0)
    config_enabled = models.BooleanField(default=True, help_text="Daily configuration backup over SSH when an SSH credential is set")
    config_interval = models.PositiveIntegerField(default=86400, validators=[MinValueValidator(3600)])

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_profile_name")]

    def __str__(self):
        return self.name

    @classmethod
    def create_default(cls, organization):
        return cls.objects.get_or_create(organization=organization, name="Default", defaults={"is_default": True})[0]

    def interval_for(self, collector: str) -> int:
        return max(getattr(self, f"{collector}_interval"), settings.MIN_POLL_INTERVALS[collector])


class Device(TenantModel):
    class Type(models.TextChoices):
        ROUTER = "router", "Router"
        SWITCH = "switch", "Switch"
        FIREWALL = "firewall", "Firewall"
        ACCESS_POINT = "access_point", "Wireless access point"
        VPN_GATEWAY = "vpn_gateway", "VPN gateway"
        SERVER = "server", "Server"
        OTHER = "other", "Other"

    class Vendor(models.TextChoices):
        MIKROTIK = "mikrotik", "MikroTik"
        CISCO = "cisco", "Cisco"
        UBIQUITI = "ubiquiti", "Ubiquiti"
        TPLINK = "tplink", "TP-Link"
        JUNIPER = "juniper", "Juniper"
        LINUX = "linux", "Linux / net-snmp"
        FORTINET = "fortinet", "Fortinet"
        HUAWEI = "huawei", "Huawei"
        ARISTA = "arista", "Arista"
        OTHER = "other", "Other"
        UNKNOWN = "unknown", "Unknown"

    class Status(models.TextChoices):
        UNKNOWN = "unknown", "Unknown"
        UP = "up", "Up"
        WARNING = "warning", "Warning"
        DOWN = "down", "Down"
        PAUSED = "paused", "Monitoring paused"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    management_ip = models.GenericIPAddressField()
    hostname = models.CharField(max_length=255, blank=True, help_text="Informational; polling always uses management_ip")
    device_type = models.CharField(max_length=20, choices=Type.choices, default=Type.ROUTER)
    vendor = models.CharField(max_length=20, choices=Vendor.choices, default=Vendor.UNKNOWN)
    model = models.CharField(max_length=120, blank=True)
    serial_number = models.CharField(max_length=120, blank=True)
    os_version = models.CharField(max_length=120, blank=True)
    mac_address = models.CharField(max_length=17, blank=True)
    sys_object_id = models.CharField(max_length=128, blank=True)
    sys_description = models.TextField(blank=True)
    sys_name = models.CharField(max_length=255, blank=True)

    site = models.ForeignKey(Site, null=True, blank=True, on_delete=models.SET_NULL, related_name="devices")
    groups = models.ManyToManyField(DeviceGroup, blank=True, related_name="devices")
    tags = models.JSONField(default=list, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    monitoring_profile = models.ForeignKey(MonitoringProfile, on_delete=models.PROTECT, related_name="devices")
    snmp_credential = models.ForeignKey(
        CredentialProfile, null=True, blank=True, on_delete=models.PROTECT, related_name="snmp_devices"
    )
    routeros_credential = models.ForeignKey(
        CredentialProfile, null=True, blank=True, on_delete=models.PROTECT, related_name="routeros_devices"
    )
    ssh_credential = models.ForeignKey(
        CredentialProfile, null=True, blank=True, on_delete=models.PROTECT, related_name="ssh_devices"
    )
    ssh_host_key_sha256 = models.CharField(max_length=64, blank=True, help_text="Pinned on first connection (TOFU) unless set")
    monitoring_enabled = models.BooleanField(default=True)
    flow_enabled = models.BooleanField(default=False, help_text="Accept NetFlow/IPFIX/sFlow exported from management_ip")
    flow_sampling_rate = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNKNOWN, db_index=True)
    status_reasons = models.JSONField(default=list, blank=True)
    status_changed_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    uptime_seconds = models.BigIntegerField(null=True, blank=True)
    last_boot_at = models.DateTimeField(null=True, blank=True)
    # Most recent value of each headline metric, so lists/dashboards don't scan the metric table.
    latest = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["organization", "management_ip"], name="uniq_device_ip")]
        indexes = [models.Index(fields=["organization", "status"])]

    def __str__(self):
        return f"{self.name} ({self.management_ip})"


class Interface(TenantModel):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="interfaces")
    name = models.CharField(max_length=128)
    if_index = models.IntegerField(null=True, blank=True)
    description = models.CharField(max_length=255, blank=True)
    if_type = models.CharField(max_length=64, blank=True)
    mac_address = models.CharField(max_length=17, blank=True)
    speed_bps = models.BigIntegerField(null=True, blank=True)
    admin_up = models.BooleanField(null=True)
    oper_up = models.BooleanField(null=True)
    last_change_at = models.DateTimeField(null=True, blank=True)
    monitored = models.BooleanField(default=True)
    is_uplink = models.BooleanField(default=False, help_text="Counts toward network-wide bandwidth totals")
    counter_bits = models.PositiveSmallIntegerField(default=64)
    # {"snmp": {"in": .., "out": .., "ts": ..}, "routeros": {...}} — previous readings for rate math
    counter_state = models.JSONField(default=dict, blank=True)
    in_bps = models.FloatField(null=True, blank=True)
    out_bps = models.FloatField(null=True, blank=True)
    utilization_pct = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["device", "if_index", "name"]
        constraints = [models.UniqueConstraint(fields=["device", "name"], name="uniq_interface_name")]

    def __str__(self):
        return f"{self.device.name}:{self.name}"


class DeviceEvent(TenantModel):
    class Kind(models.TextChoices):
        STATUS_CHANGE = "status_change", "Status change"
        REBOOT = "reboot", "Reboot detected"
        LINK_DOWN = "link_down", "Interface down"
        LINK_UP = "link_up", "Interface up"
        VERSION_CHANGE = "version_change", "Software version changed"
        IDENTITY_CHANGE = "identity_change", "Identity/serial changed"
        POLL_ERROR = "poll_error", "Collector error"
        POLL_RECOVERED = "poll_recovered", "Collector recovered"
        THRESHOLD = "threshold", "Threshold crossed"
        DISCOVERED = "discovered", "Device adopted from discovery"
        NEW_MAC = "new_mac", "New MAC address on the network"
        VPN_CONNECTED = "vpn_connected", "VPN session started"
        VPN_DISCONNECTED = "vpn_disconnected", "VPN session ended"
        FIREWALL_CHANGE = "firewall_change", "Firewall rules changed"
        CONFIG_CHANGE = "config_change", "Configuration changed"
        HOST_KEY_CHANGED = "host_key_changed", "SSH host key changed"
        CHECK_FAILED = "check_failed", "Service check failing"
        CHECK_RECOVERED = "check_recovered", "Service check recovered"

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        CRITICAL = "critical", "Critical"

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="events")
    interface = models.ForeignKey(Interface, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=24, choices=Kind.choices)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.INFO)
    message = models.CharField(max_length=300)
    data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "-created_at"]),
            models.Index(fields=["device", "-created_at"]),
        ]

    def __str__(self):
        return f"[{self.severity}] {self.message}"
