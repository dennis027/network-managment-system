import uuid

from django.conf import settings
from django.db import models
from django.utils.text import slugify

from apps.core.models import TimeStampedModel


class Organization(TimeStampedModel):
    class Plan(models.TextChoices):
        FREE = "free", "Free"
        PRO = "pro", "Professional"
        ENTERPRISE = "enterprise", "Enterprise"

    class Kind(models.TextChoices):
        ISP = "isp", "Internet Service Provider"
        MSP = "msp", "Managed Service Provider"
        ENTERPRISE = "enterprise", "Enterprise / Corporate IT"
        EDUCATION = "education", "School / University"
        HOSPITALITY = "hospitality", "Hotel / Hospitality"
        OTHER = "other", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.OTHER)
    plan = models.CharField(max_length=20, choices=Plan.choices, default=Plan.FREE)
    max_devices = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True)
    timezone = models.CharField(max_length=64, default="UTC")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:120] or "org"
            slug, n = base, 1
            while Organization.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                n += 1
                slug = f"{base}-{n}"
            self.slug = slug
        super().save(*args, **kwargs)

    def authorised_cidrs(self) -> list:
        return list(self.authorised_networks.values_list("cidr", flat=True))


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    ADMIN = "admin", "Administrator"
    OPERATOR = "operator", "Operator"
    VIEWER = "viewer", "Viewer"


ROLE_RANK = {Role.VIEWER: 10, Role.OPERATOR: 20, Role.ADMIN: 30, Role.OWNER: 40}


class Membership(TimeStampedModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.VIEWER)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "user"], name="uniq_membership")]

    def __str__(self):
        return f"{self.user} @ {self.organization} ({self.role})"

    def has_role(self, minimum: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[minimum]


class AuthorisedNetwork(TimeStampedModel):
    """A network range the organisation attests it is authorised to monitor and scan."""

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="authorised_networks")
    cidr = models.CharField(max_length=49)
    description = models.CharField(max_length=200, blank=True)
    attested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    allow_discovery = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "cidr"], name="uniq_org_cidr")]
        ordering = ["cidr"]

    def __str__(self):
        return self.cidr
