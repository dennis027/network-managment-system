from django.db import models


class Collector(models.TextChoices):
    ICMP = "icmp", "ICMP"
    SNMP = "snmp", "SNMP"
    ROUTEROS = "routeros", "RouterOS API"
    CONFIG = "config", "Configuration backup (SSH)"


class PollState(models.Model):
    """Scheduler bookkeeping: one row per (device, collector)."""

    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="poll_states")
    collector = models.CharField(max_length=10, choices=Collector.choices)
    enabled = models.BooleanField(default=True)
    next_due = models.DateTimeField(db_index=True)
    last_started_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    last_duration_ms = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "collector"], name="uniq_poll_state")]
        indexes = [models.Index(fields=["enabled", "next_due"])]

    def __str__(self):
        return f"{self.device_id}:{self.collector}"


class MetricSample(models.Model):
    """Raw time-series point. Narrow by design; see docs/database.md for the scaling path.

    Metric names are dotted keys, e.g. `cpu.load_pct`, `icmp.rtt_avg_ms`, `if.in_bps`.
    """

    organization = models.ForeignKey("organizations.Organization", on_delete=models.CASCADE, related_name="+")
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="+")
    interface = models.ForeignKey("devices.Interface", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=64)
    value = models.FloatField()
    ts = models.DateTimeField()

    class Meta:
        indexes = [
            models.Index(fields=["device", "name", "ts"], name="metric_dev_name_ts"),
            models.Index(fields=["interface", "name", "ts"], name="metric_if_name_ts"),
            models.Index(fields=["ts"], name="metric_ts"),
        ]


class MetricRollup(models.Model):
    """Hourly aggregate kept long after raw samples expire."""

    organization = models.ForeignKey("organizations.Organization", on_delete=models.CASCADE, related_name="+")
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="+")
    interface = models.ForeignKey("devices.Interface", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=64)
    bucket = models.DateTimeField()
    avg = models.FloatField()
    min = models.FloatField()
    max = models.FloatField()
    count = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device", "interface", "name", "bucket"], name="uniq_rollup"),
        ]
        indexes = [models.Index(fields=["device", "name", "bucket"], name="rollup_dev_name_bucket")]


class RollupCursor(models.Model):
    """Remembers the last hour bucket that was fully aggregated."""

    key = models.CharField(max_length=32, primary_key=True)
    last_bucket = models.DateTimeField()

