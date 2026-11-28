"""Tenant resolution and role-based permissions.

The active organisation comes from the `X-Organization-ID` header. If omitted and the user belongs to
exactly one organisation, that one is used. Membership is verified on every request; there is no way to
address another tenant's objects because every queryset is filtered by `request.organization`.
"""
from rest_framework import exceptions, permissions

from apps.organizations.models import Membership, Role

HEADER = "HTTP_X_ORGANIZATION_ID"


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


class OrgPermission(permissions.BasePermission):
    """Read = any member. Writes need `view.write_role` (default admin). Per-action overrides via
    `view.action_roles = {"poll_now": Role.OPERATOR}`."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        membership = resolve_membership(request)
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
    """Scopes querysets to the active organisation and stamps it on create."""

    permission_classes = [OrgPermission]
    tenant_field = "organization"

    def get_queryset(self):
        qs = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):  # OpenAPI schema generation
            return qs.none()
        return qs.filter(**{self.tenant_field: self.request.organization})

    def perform_create(self, serializer):
        serializer.save(organization=self.request.organization)

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if hasattr(self.request, "organization"):
            ctx["organization"] = self.request.organization
        return ctx
