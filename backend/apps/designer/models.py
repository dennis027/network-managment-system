from django.conf import settings
from django.db import models

from apps.core.models import TenantModel


class NetworkDesign(TenantModel):
    """A drawn network (devices, cables, configuration) used for what-if simulation. Not tied to live devices."""

    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    data = models.JSONField(default=dict)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-updated_at"]
        constraints = [models.UniqueConstraint(fields=["organization", "name"], name="uniq_design_name")]

    def __str__(self):
        return self.name
