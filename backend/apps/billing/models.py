from django.db import models

from apps.core.models import TenantModel

FEATURES = {
    "flows": "NetFlow / IPFIX / sFlow traffic analytics",
    "config_backups": "SSH configuration backups & change tracking",
    "service_checks": "TCP / HTTP / DNS service checks",
    "sms": "SMS notifications",
    "sla": "SLA policies & compliance reports",
    "scheduled_reports": "Scheduled & emailed reports",
    "customer_portal": "Customer portal (members restricted to device groups)",
    "msp": "Manage customer organisations (MSP)",
}


class Plan(models.Model):
    code = models.SlugField(max_length=32, unique=True)
    name = models.CharField(max_length=64)
    max_devices = models.PositiveIntegerField(help_text="0 = unlimited")
    max_users = models.PositiveIntegerField(help_text="0 = unlimited")
    min_poll_interval = models.PositiveIntegerField(default=60, help_text="Fastest SNMP/API polling allowed (seconds)")
    features = models.JSONField(default=list)
    price_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="USD")
    public = models.BooleanField(default=True)
    sort = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort"]

    def __str__(self):
        return self.name


class SlaPolicy(TenantModel):
    name = models.CharField(max_length=120)
    target_pct = models.FloatField(default=99.9)
    all_devices = models.BooleanField(default=False)
    devices = models.ManyToManyField("devices.Device", blank=True, related_name="+")
    groups = models.ManyToManyField("devices.DeviceGroup", blank=True, related_name="+")
    sites = models.ManyToManyField("devices.Site", blank=True, related_name="+")

    class Meta:
        ordering = ["name"]

    def device_ids(self):
        from django.db.models import Q

        from apps.devices.models import Device

        qs = Device.objects.filter(organization_id=self.organization_id)
        if not self.all_devices:
            qs = qs.filter(Q(pk__in=self.devices.all()) | Q(groups__in=self.groups.all()) | Q(site__in=self.sites.all()))
        return list(qs.values_list("pk", flat=True).distinct())
