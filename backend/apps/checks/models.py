from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import TenantModel


class ServiceCheck(TenantModel):
    class Kind(models.TextChoices):
        TCP = "tcp", "TCP connect"
        HTTP = "http", "HTTP(S) request"
        DNS = "dns", "DNS resolution"

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.CASCADE, related_name="service_checks")
    target = models.CharField(max_length=255, help_text="IP or hostname (TCP/HTTP host, or the DNS server to query)")
    port = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(65535)])
    url_path = models.CharField(max_length=255, default="/", blank=True)
    use_tls = models.BooleanField(default=False)
    expected_status = models.PositiveIntegerField(null=True, blank=True)
    dns_query = models.CharField(max_length=255, blank=True, help_text="Name to resolve (DNS checks)")
    interval = models.PositiveIntegerField(default=60, validators=[MinValueValidator(30)])
    timeout = models.FloatField(default=5.0, validators=[MinValueValidator(0.5), MaxValueValidator(30)])
    failures_before_alert = models.PositiveSmallIntegerField(default=2)
    enabled = models.BooleanField(default=True)

    next_due = models.DateTimeField(null=True, blank=True, db_index=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_ok = models.BooleanField(null=True)
    last_latency_ms = models.FloatField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    tls_days_left = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ["name"]


class CheckResult(models.Model):
    service_check = models.ForeignKey(ServiceCheck, on_delete=models.CASCADE, related_name="results")
    ts = models.DateTimeField(db_index=True)
    ok = models.BooleanField()
    latency_ms = models.FloatField(null=True)
    detail = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-ts"]
        indexes = [models.Index(fields=["service_check", "-ts"])]
