from django.conf import settings
from django.db import models

from apps.core.models import TenantModel


class DiscoveryJob(TenantModel):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    cidr = models.CharField(max_length=49)
    snmp_credential = models.ForeignKey(
        "devices.CredentialProfile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    error = models.CharField(max_length=300, blank=True)
    hosts_total = models.PositiveIntegerField(default=0)
    hosts_alive = models.PositiveIntegerField(default=0)
    hosts_snmp = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Discovery {self.cidr} ({self.status})"


class DiscoveredHost(TenantModel):
    job = models.ForeignKey(DiscoveryJob, on_delete=models.CASCADE, related_name="hosts")
    ip_address = models.GenericIPAddressField()
    alive = models.BooleanField(default=False)
    rtt_ms = models.FloatField(null=True, blank=True)
    snmp_responded = models.BooleanField(default=False)
    sys_name = models.CharField(max_length=255, blank=True)
    sys_description = models.TextField(blank=True)
    sys_object_id = models.CharField(max_length=128, blank=True)
    vendor = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=120, blank=True)
    device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["ip_address"]
        constraints = [models.UniqueConstraint(fields=["job", "ip_address"], name="uniq_job_host")]
