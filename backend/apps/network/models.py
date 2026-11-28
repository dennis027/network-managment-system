"""Per-device detail tables refreshed by collectors (sessions, wireless, leases, neighbours) and the
organisation-wide MAC registry. Rows that disappear are kept as history (active=False, ended_at)."""
from django.db import models

from apps.core.models import TenantModel


class PPPSession(TenantModel):
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="ppp_sessions")
    name = models.CharField(max_length=128)
    service = models.CharField(max_length=16)  # pppoe, l2tp, pptp, ovpn, sstp, wireguard
    address = models.CharField(max_length=64, blank=True)
    caller_id = models.CharField(max_length=64, blank=True)
    started_at = models.DateTimeField()
    last_seen = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["device", "active"]), models.Index(fields=["organization", "name"])]


class WirelessClient(TenantModel):
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="wireless_clients")
    mac_address = models.CharField(max_length=17)
    interface = models.CharField(max_length=64, blank=True)
    signal_dbm = models.IntegerField(null=True, blank=True)
    uptime_seconds = models.BigIntegerField(null=True, blank=True)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["-last_seen"]
        constraints = [models.UniqueConstraint(fields=["device", "mac_address"], name="uniq_wireless_client")]


class DhcpLease(TenantModel):
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="dhcp_leases")
    address = models.CharField(max_length=64)
    mac_address = models.CharField(max_length=17, blank=True)
    hostname = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=24, blank=True)
    server = models.CharField(max_length=64, blank=True)
    last_seen = models.DateTimeField()

    class Meta:
        ordering = ["address"]
        constraints = [models.UniqueConstraint(fields=["device", "address"], name="uniq_dhcp_lease")]


class KnownMac(TenantModel):
    """Every MAC address the organisation's devices have reported (ARP, DHCP, wireless, neighbours)."""

    mac_address = models.CharField(max_length=17)
    ip_address = models.CharField(max_length=64, blank=True)
    hostname = models.CharField(max_length=128, blank=True)
    vendor_hint = models.CharField(max_length=64, blank=True)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    seen_on = models.ForeignKey("devices.Device", null=True, on_delete=models.SET_NULL, related_name="+")
    source = models.CharField(max_length=16)  # arp, dhcp, wireless, neighbor
    trusted = models.BooleanField(default=False, help_text="Acknowledged by an operator")

    class Meta:
        ordering = ["-first_seen"]
        constraints = [models.UniqueConstraint(fields=["organization", "mac_address"], name="uniq_known_mac")]


class Neighbor(TenantModel):
    class Protocol(models.TextChoices):
        LLDP = "lldp", "LLDP"
        CDP = "cdp", "CDP"
        MNDP = "mndp", "MikroTik neighbour discovery"

    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="neighbors")
    local_interface = models.CharField(max_length=128, blank=True)
    protocol = models.CharField(max_length=8, choices=Protocol.choices)
    remote_name = models.CharField(max_length=255, blank=True)
    remote_address = models.CharField(max_length=64, blank=True)
    remote_mac = models.CharField(max_length=17, blank=True)
    remote_port = models.CharField(max_length=128, blank=True)
    remote_platform = models.CharField(max_length=128, blank=True)
    remote_device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    last_seen = models.DateTimeField()

    class Meta:
        ordering = ["device", "local_interface"]
        constraints = [
            models.UniqueConstraint(fields=["device", "protocol", "local_interface", "remote_name", "remote_port"], name="uniq_neighbor")
        ]


class ManualLink(TenantModel):
    """Operator-drawn link for custom diagrams (e.g. wireless backhaul without LLDP)."""

    a_device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="+")
    a_interface = models.CharField(max_length=128, blank=True)
    b_device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="+")
    b_interface = models.CharField(max_length=128, blank=True)
    label = models.CharField(max_length=120, blank=True)
    kind = models.CharField(max_length=16, default="ethernet")  # ethernet, wireless, vpn, wan


class TopologyLayout(TenantModel):
    name = models.CharField(max_length=64, default="default")
    positions = models.JSONField(default=dict)  # {device_id: {x, y}}

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_layout")]


class RouterState(TenantModel):
    """Configuration visibility from the RouterOS API (no SSH needed): rule fingerprints and counts."""

    device = models.OneToOneField("devices.Device", on_delete=models.CASCADE, related_name="router_state")
    firewall_sha256 = models.CharField(max_length=64, blank=True)
    filter_rules = models.PositiveIntegerField(default=0)
    nat_rules = models.PositiveIntegerField(default=0)
    address_list_entries = models.PositiveIntegerField(default=0)
    routes = models.PositiveIntegerField(default=0)
    simple_queues = models.PositiveIntegerField(default=0)
