from django.conf import settings
from django.db import models

from apps.core.fields import EncryptedJSONField
from apps.core.models import TenantModel


class Severity(models.TextChoices):
    INFO = "info", "Info"
    WARNING = "warning", "Warning"
    CRITICAL = "critical", "Critical"


SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}


class NotificationChannel(TenantModel):
    class Kind(models.TextChoices):
        EMAIL = "email", "Email"
        TELEGRAM = "telegram", "Telegram"
        WEBHOOK = "webhook", "Webhook"
        SMS = "sms", "SMS"
        IN_APP = "in_app", "In-app"

    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    config = models.JSONField(default=dict, blank=True)  # non-secret: recipients, chat_id, url, provider, numbers
    secret = EncryptedJSONField(default=dict, blank=True)  # bot token, API keys, webhook signing secret
    min_severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.WARNING)
    enabled = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_channel_name")]

    def __str__(self):
        return f"{self.name} ({self.kind})"


class AlertRule(TenantModel):
    class Trigger(models.TextChoices):
        DEVICE_STATUS = "device_status", "Device status"
        METRIC = "metric", "Metric threshold"
        EVENT = "event", "Device event"

    name = models.CharField(max_length=120)
    enabled = models.BooleanField(default=True)
    trigger = models.CharField(max_length=16, choices=Trigger.choices)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.WARNING)

    statuses = models.JSONField(default=list, blank=True, help_text='device_status: e.g. ["down"] or ["down","warning"]')
    metric = models.CharField(max_length=64, blank=True, help_text="metric: e.g. cpu.load_pct, icmp.rtt_avg_ms, if.util_pct")
    operator = models.CharField(max_length=2, default=">=", choices=[(o, o) for o in (">", ">=", "<", "<=")])
    threshold = models.FloatField(null=True, blank=True)
    for_cycles = models.PositiveSmallIntegerField(default=1, help_text="Consecutive evaluations (1/min) before firing")
    event_kinds = models.JSONField(default=list, blank=True, help_text='event: e.g. ["reboot","link_down","new_mac"]')

    all_devices = models.BooleanField(default=True)
    devices = models.ManyToManyField("devices.Device", blank=True, related_name="+")
    groups = models.ManyToManyField("devices.DeviceGroup", blank=True, related_name="+")
    sites = models.ManyToManyField("devices.Site", blank=True, related_name="+")
    tags = models.JSONField(default=list, blank=True)

    channels = models.ManyToManyField(NotificationChannel, blank=True, related_name="rules")
    escalation_channels = models.ManyToManyField(NotificationChannel, blank=True, related_name="escalation_rules")
    escalate_after_minutes = models.PositiveIntegerField(null=True, blank=True)
    repeat_minutes = models.PositiveIntegerField(null=True, blank=True)
    auto_resolve_minutes = models.PositiveIntegerField(default=60, help_text="event rules: resolve after this long without recurrence")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Incident(TenantModel):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        ACKNOWLEDGED = "acknowledged", "Acknowledged"
        RESOLVED = "resolved", "Resolved"

    rule = models.ForeignKey(AlertRule, null=True, on_delete=models.SET_NULL, related_name="incidents")
    device = models.ForeignKey("devices.Device", null=True, on_delete=models.CASCADE, related_name="incidents")
    interface = models.ForeignKey("devices.Interface", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    fingerprint = models.CharField(max_length=128, db_index=True)
    status = models.CharField(max_length=14, choices=Status.choices, default=Status.OPEN, db_index=True)
    severity = models.CharField(max_length=10, choices=Severity.choices)
    title = models.CharField(max_length=300)
    detail = models.TextField(blank=True)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    occurrences = models.PositiveIntegerField(default=1)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    resolved_at = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    last_notified_at = models.DateTimeField(null=True, blank=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    suppressed = models.BooleanField(default=False, help_text="Opened during a maintenance window: no notifications")

    class Meta:
        ordering = ["-first_seen"]
        indexes = [models.Index(fields=["organization", "status", "-first_seen"])]

    def __str__(self):
        return self.title


class IncidentActivity(models.Model):
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name="activity")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=24)  # opened, recurred, acknowledged, note, escalated, resolved, notified, grouped
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class Notification(TenantModel):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    incident = models.ForeignKey(Incident, null=True, on_delete=models.CASCADE, related_name="notifications")
    channel = models.ForeignKey(NotificationChannel, null=True, on_delete=models.SET_NULL, related_name="notifications")
    reason = models.CharField(max_length=12)  # opened, repeat, escalation, resolved, test
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class MaintenanceWindow(TenantModel):
    name = models.CharField(max_length=120)
    reason = models.CharField(max_length=300, blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    all_devices = models.BooleanField(default=False)
    devices = models.ManyToManyField("devices.Device", blank=True, related_name="+")
    groups = models.ManyToManyField("devices.DeviceGroup", blank=True, related_name="+")
    sites = models.ManyToManyField("devices.Site", blank=True, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-starts_at"]


class UserNotification(models.Model):
    """In-app inbox entry."""

    organization = models.ForeignKey("organizations.Organization", on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="inbox")
    incident = models.ForeignKey(Incident, null=True, on_delete=models.CASCADE, related_name="+")
    title = models.CharField(max_length=300)
    severity = models.CharField(max_length=10, choices=Severity.choices)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "read_at"])]
