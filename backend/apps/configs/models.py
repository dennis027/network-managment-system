from django.db import models

from apps.core.models import TenantModel


class ConfigBackup(TenantModel):
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="config_backups")
    command = models.CharField(max_length=128)
    content = models.TextField()
    sha256 = models.CharField(max_length=64, db_index=True)
    size = models.PositiveIntegerField()
    changed = models.BooleanField(default=False)
    diff = models.TextField(blank=True)
    lines_added = models.PositiveIntegerField(default=0)
    lines_removed = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["device", "-created_at"])]
