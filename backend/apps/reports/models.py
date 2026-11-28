from django.conf import settings
from django.db import models

from apps.core.models import TenantModel

KINDS = [
    ("availability", "Network availability & device uptime"),
    ("bandwidth", "Bandwidth consumption & peak traffic"),
    ("resources", "CPU, memory & temperature"),
    ("interfaces", "Interface utilisation"),
    ("vpn", "VPN & PPPoE usage"),
    ("incidents", "Incidents & alert history"),
    ("customers", "Per-customer data usage (queues / PPPoE)"),
    ("sla", "SLA compliance"),
    ("monthly", "Monthly network performance (executive summary)"),
]
FORMATS = [("pdf", "PDF"), ("csv", "CSV")]


class Report(TenantModel):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    kind = models.CharField(max_length=16, choices=KINDS)
    format = models.CharField(max_length=4, choices=FORMATS, default="pdf")
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    params = models.JSONField(default=dict, blank=True)  # {"group": id, "site": id, "devices": [...], "sla_policy": id}
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED)
    error = models.CharField(max_length=300, blank=True)
    content = models.BinaryField(null=True, blank=True)
    filename = models.CharField(max_length=200, blank=True)
    size = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    schedule = models.ForeignKey("ReportSchedule", null=True, blank=True, on_delete=models.SET_NULL, related_name="reports")

    class Meta:
        ordering = ["-created_at"]


class ReportSchedule(TenantModel):
    class Frequency(models.TextChoices):
        DAILY = "daily", "Daily (previous day)"
        WEEKLY = "weekly", "Weekly (previous Mon–Sun)"
        MONTHLY = "monthly", "Monthly (previous calendar month)"

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=16, choices=KINDS)
    format = models.CharField(max_length=4, choices=FORMATS, default="pdf")
    frequency = models.CharField(max_length=8, choices=Frequency.choices)
    params = models.JSONField(default=dict, blank=True)
    recipients = models.JSONField(default=list, blank=True)
    enabled = models.BooleanField(default=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
