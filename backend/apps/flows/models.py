from django.db import models


class FlowSummary(models.Model):
    """Per exporter, per minute totals."""

    organization = models.ForeignKey("organizations.Organization", on_delete=models.CASCADE, related_name="+")
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="+")
    bucket = models.DateTimeField()
    bytes = models.BigIntegerField()
    packets = models.BigIntegerField()
    flows = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "bucket"], name="uniq_flow_summary")]
        indexes = [models.Index(fields=["organization", "bucket"])]


class FlowTalker(models.Model):
    """Top-N per exporter per minute. kind: src (top sources), dst (top destinations), app (protocol/port)."""

    organization = models.ForeignKey("organizations.Organization", on_delete=models.CASCADE, related_name="+")
    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="+")
    bucket = models.DateTimeField()
    kind = models.CharField(max_length=3)
    key = models.CharField(max_length=64)
    bytes = models.BigIntegerField()
    packets = models.BigIntegerField()

    class Meta:
        indexes = [models.Index(fields=["organization", "kind", "bucket"]), models.Index(fields=["device", "kind", "bucket"])]
