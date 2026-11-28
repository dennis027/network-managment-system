"""Tenant resolution and role-based permissions.

The active organisation comes from the `X-Organization-ID` header. If omitted and the user belongs to
exactly one organisation, that one is used. Membership is verified on every request; every queryset is
filtered by `request.organization`.

MSP inheritance: an admin/owner of an organisation with the `msp` feature acts with the same role in the
organisations it manages (`Organization.parent`).

Customer portal: a membership restricted to device groups is read-only and only sees those devices.
Views opt in with `device_lookup` (ORM path to the device, e.g. "device" or "pk") or `customer_ok = True`;
every other endpoint is closed to restricted members.
"""
from rest_framework import exceptions, permissions

from apps.organizations.models import ROLE_RANK, Membership, Organization, Role

HEADER = "HTTP_X_ORGANIZATION_ID"


def _msp_membership(user, org_id):
    try:
        org = Organization.objects.select_related("parent").filter(pk=org_id, is_active=True).first()
    except Exception:
        return None
    if org is None or org.parent_id is None or not org.parent.is_active:
        return None
    parent_m = Membership.objects.filter(user=user, organization_id=org.parent_id).first()
    if parent_m is None or ROLE_RANK[parent_m.role] < ROLE_RANK[Role.ADMIN]:
        return None
    from apps.billing.limits import has_feature

    if not has_feature(org.parent, "msp"):
        return None
    virtual = Membership(organization=org, user=user, role=parent_m.role)
    virtual.via_msp = org.parent
    virtual._restricted = None
    return virtual


def resolve_membership(request):
    if hasattr(request, "_membership"):
        return request._membership
    user = request.user
    if not user or not user.is_authenticated:
        return None
    qs = Membership.objects.select_related("organization").filter(user=user, organization__is_active=True)
    org_id = request.META.get(HEADER)
    if org_id:
        try:
            membership = qs.filter(organization_id=org_id).first()
        except Exception:  # malformed UUID
            membership = None
        if membership is None:
            membership = _msp_membership(user, org_id)
        if membership is None:
            # Same response whether the org doesn't exist or isn't yours: no tenant enumeration.
            raise exceptions.PermissionDenied("Not a member of that organization")
    else:
        memberships = list(qs[:2])
        if len(memberships) != 1:
            raise exceptions.ValidationError({"detail": "Send the X-Organization-ID header to select an organization"})
        membership = memberships[0]
    request._membership = membership
    request.organization = membership.organization
    return membership


def allowed_device_ids(request):
    """None = unrestricted; otherwise the set of device PKs a customer-portal member may see."""
    m = resolve_membership(request)
    if m is None:
        return set()
    if not hasattr(m, "_restricted"):
        groups = list(m.device_groups.values_list("pk", flat=True)) if m.pk else []
        if groups:
            from apps.devices.models import Device

            m._restricted = set(Device.objects.filter(organization=m.organization, groups__in=groups).values_list("pk", flat=True))
        else:
            m._restricted = None
    return m._restricted


class OrgPermission(permissions.BasePermission):
    """Read = any member. Writes need `view.write_role` (default admin). Per-action overrides via
    `view.action_roles = {"poll_now": Role.OPERATOR}`. Restricted (customer) members: read-only and only
    on views that declare `device_lookup` or `customer_ok`."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        membership = resolve_membership(request)
        if allowed_device_ids(request) is not None:
            if not (getattr(view, "device_lookup", None) or getattr(view, "customer_ok", False)):
                return False
            if request.method not in permissions.SAFE_METHODS and not getattr(view, "customer_ok", False):
                return False
        action = getattr(view, "action", None)
        overrides = getattr(view, "action_roles", {})
        if action in overrides:
            needed = overrides[action]
        elif request.method in permissions.SAFE_METHODS:
            needed = getattr(view, "read_role", Role.VIEWER)
        else:
            needed = getattr(view, "write_role", Role.ADMIN)
        return membership.has_role(needed)


class TenantQuerysetMixin:
    """Scopes querysets to the active organisation (and customer device scope) and stamps it on create."""

    permission_classes = [OrgPermission]
    tenant_field = "organization"
    device_lookup = None

    def get_queryset(self):
        qs = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):  # OpenAPI schema generation
            return qs.none()
        qs = qs.filter(**{self.tenant_field: self.request.organization})
        allowed = allowed_device_ids(self.request)
        if allowed is not None and self.device_lookup:
            qs = qs.filter(**{f"{self.device_lookup}__in": allowed})
        return qs

    def perform_create(self, serializer):
        serializer.save(organization=self.request.organization)

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if hasattr(self.request, "organization"):
            ctx["organization"] = self.request.organization
        return ctx
