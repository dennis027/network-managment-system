from django.db import transaction
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.audit.service import record
from apps.core.tenancy import OrgPermission, TenantQuerysetMixin

from .models import AuthorisedNetwork, Membership, Organization, Role
from .serializers import AuthorisedNetworkSerializer, MembershipSerializer, OrganizationSerializer


class OrganizationViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """List the caller's organisations, create a new one (caller becomes owner), and read/update the
    active one at /organizations/current/."""

    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from django.db.models import Q

        from .models import ROLE_RANK

        msp_parents = [m.organization_id for m in Membership.objects.filter(user=self.request.user) if ROLE_RANK[m.role] >= ROLE_RANK[Role.ADMIN]]
        return Organization.objects.filter(
            Q(memberships__user=self.request.user) | Q(parent_id__in=msp_parents), is_active=True
        ).distinct().order_by("name")

    @transaction.atomic
    def perform_create(self, serializer):
        from django.conf import settings

        org = serializer.save(plan=settings.DEFAULT_PLAN)
        Membership.objects.create(organization=org, user=self.request.user, role=Role.OWNER)
        from apps.devices.models import MonitoringProfile

        MonitoringProfile.create_default(org)
        record("org.created", request=self.request, organization=org, target=org)

    @action(detail=False, methods=["get", "patch"], permission_classes=[OrgPermission])
    def current(self, request):
        org = request.organization
        if request.method == "PATCH":
            if not request._membership.has_role(Role.OWNER):
                return Response({"detail": "Owner role required"}, status=status.HTTP_403_FORBIDDEN)
            s = OrganizationSerializer(org, data=request.data, partial=True)
            s.is_valid(raise_exception=True)
            s.save()
            record("org.updated", request=request, target=org, metadata=request.data)
            return Response(s.data)
        return Response(OrganizationSerializer(org).data)

    @action(detail=False, methods=["get"], permission_classes=[OrgPermission])
    def usage(self, request):
        from apps.billing.limits import usage

        return Response(usage(request.organization))

    @action(detail=False, methods=["get", "post"], permission_classes=[OrgPermission])
    def customers(self, request):
        """MSP: list or create managed customer organisations. Requires the `msp` plan feature and admin role."""
        from apps.billing.limits import require_feature

        org = request.organization
        if not request._membership.has_role(Role.ADMIN):
            return Response({"detail": "Admin role required"}, status=status.HTTP_403_FORBIDDEN)
        require_feature(org, "msp")
        if request.method == "GET":
            return Response(OrganizationSerializer(org.customers.filter(is_active=True), many=True).data)
        s = OrganizationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        with transaction.atomic():
            child = s.save(parent=org, plan=request.data.get("plan") if request.data.get("plan") in ("free", "pro", "enterprise") else "pro")
            from apps.devices.models import MonitoringProfile

            MonitoringProfile.create_default(child)
        record("msp.customer_created", request=request, target=child, metadata={"customer": child.name})
        return Response(OrganizationSerializer(child).data, status=status.HTTP_201_CREATED)


class MembershipViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = Membership.objects.select_related("user")
    serializer_class = MembershipSerializer
    write_role = Role.ADMIN

    def _guard(self, membership):
        actor = self.request._membership
        if membership.role == Role.OWNER and actor.role != Role.OWNER:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("Only owners can modify owners")
        if membership.role == Role.OWNER:
            owners = Membership.objects.filter(organization=membership.organization, role=Role.OWNER).count()
            if owners <= 1 and (self.action == "destroy" or self.request.data.get("role", Role.OWNER) != Role.OWNER):
                from rest_framework.exceptions import ValidationError

                raise ValidationError("An organization must keep at least one owner")

    def perform_create(self, serializer):
        m = serializer.save(organization=self.request.organization)
        record("member.added", request=self.request, target=m, metadata={"role": m.role, "user": m.user.email})

    def perform_update(self, serializer):
        self._guard(serializer.instance)
        m = serializer.save()
        record("member.role_changed", request=self.request, target=m, metadata={"role": m.role, "user": m.user.email})

    def perform_destroy(self, instance):
        self._guard(instance)
        record("member.removed", request=self.request, target=instance, metadata={"user": instance.user.email})
        instance.delete()


class AuthorisedNetworkViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    """Ranges the organisation may monitor/scan. Owner-only to change: this is the scan authorisation."""

    queryset = AuthorisedNetwork.objects.select_related("attested_by")
    serializer_class = AuthorisedNetworkSerializer
    write_role = Role.OWNER
    read_role = Role.OPERATOR

    def perform_create(self, serializer):
        n = serializer.save(organization=self.request.organization, attested_by=self.request.user)
        record("network.authorised", request=self.request, target=n, metadata={"cidr": n.cidr})

    def perform_update(self, serializer):
        n = serializer.save(attested_by=self.request.user)
        record("network.updated", request=self.request, target=n, metadata={"cidr": n.cidr})

    def perform_destroy(self, instance):
        record("network.revoked", request=self.request, target=instance, metadata={"cidr": instance.cidr})
        instance.delete()
