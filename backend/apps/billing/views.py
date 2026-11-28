import re
from datetime import datetime, timezone as dt_tz

from django.db.models import Count
from rest_framework import mixins, permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.audit.service import record
from apps.core.tenancy import TenantQuerysetMixin, allowed_device_ids
from apps.devices.models import Device, DeviceGroup, Site
from apps.devices.serializers import OrgScopedPrimaryKeyRelatedField
from apps.organizations.models import Organization
from apps.reports import data as report_data

from . import limits
from .models import FEATURES, Plan, SlaPolicy


class PlanSerializer(serializers.ModelSerializer):
    feature_names = serializers.SerializerMethodField()

    class Meta:
        model = Plan
        fields = ["code", "name", "max_devices", "max_users", "min_poll_interval", "features", "feature_names", "price_monthly", "currency"]

    def get_feature_names(self, obj):
        return [FEATURES.get(f, f) for f in obj.features]


class PlanViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Plan.objects.filter(public=True)
    serializer_class = PlanSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    lookup_field = "code"


class PlatformOrgSerializer(serializers.ModelSerializer):
    devices = serializers.IntegerField(read_only=True)
    members = serializers.IntegerField(read_only=True)

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "kind", "plan", "max_devices", "subscription_status", "trial_ends_at", "is_active", "parent",
                  "devices", "members", "created_at"]
        read_only_fields = ["id", "name", "slug", "kind", "devices", "members", "created_at"]

    def validate_plan(self, value):
        if not Plan.objects.filter(code=value).exists():
            raise serializers.ValidationError("Unknown plan")
        return value


class PlatformOrganizationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Platform operators (is_staff) manage subscriptions. Billing-provider webhooks would call the same update."""

    permission_classes = [permissions.IsAdminUser]
    serializer_class = PlatformOrgSerializer
    search_fields = ["name", "slug"]
    filterset_fields = ["plan", "subscription_status", "is_active"]

    def get_queryset(self):
        from django.db.models import Subquery, OuterRef, IntegerField
        from django.db.models.functions import Coalesce

        devices = Device.objects.filter(organization=OuterRef("pk")).values("organization").annotate(c=Count("pk")).values("c")
        return Organization.objects.annotate(
            devices=Coalesce(Subquery(devices, output_field=IntegerField()), 0), members=Count("memberships", distinct=True)
        ).order_by("name")

    def perform_update(self, serializer):
        org = serializer.save()
        if org.subscription_status == Organization.SubscriptionStatus.CANCELLED and org.is_active:
            org.is_active = False  # cancelled tenants stop being polled and cannot sign in to the org
            org.save(update_fields=["is_active"])
        record("platform.org_updated", request=self.request, organization=org, target=org, metadata=self.request.data)


class SlaPolicySerializer(serializers.ModelSerializer):
    devices = OrgScopedPrimaryKeyRelatedField(queryset=Device.objects.all(), many=True, required=False)
    groups = OrgScopedPrimaryKeyRelatedField(queryset=DeviceGroup.objects.all(), many=True, required=False)
    sites = OrgScopedPrimaryKeyRelatedField(queryset=Site.objects.all(), many=True, required=False)

    class Meta:
        model = SlaPolicy
        exclude = ["organization"]

    def validate_target_pct(self, v):
        if not 0 < v <= 100:
            raise serializers.ValidationError("Between 0 and 100")
        return v

    def validate(self, attrs):
        limits.require_feature(self.context["organization"], "sla")
        return attrs


def month_bounds(value):
    m = re.match(r"^(\d{4})-(\d{2})$", value or "")
    now = datetime.now(dt_tz.utc)
    year, month = (int(m.group(1)), int(m.group(2))) if m else (now.year, now.month)
    start = datetime(year, month, 1, tzinfo=dt_tz.utc)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=dt_tz.utc)
    return start, min(end, now) if start < now else end


class SlaPolicyViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = SlaPolicy.objects.all()
    serializer_class = SlaPolicySerializer
    customer_ok = True  # customers may read compliance for their devices (filtered below); writes still need admin

    @action(detail=True, methods=["get"])
    def report(self, request, pk=None):
        """?month=YYYY-MM (default: current month to date)."""
        limits.require_feature(request.organization, "sla")
        policy = self.get_object()
        start, end = month_bounds(request.query_params.get("month"))
        params = {"sla_policy": policy.pk}
        allowed = allowed_device_ids(request)
        if allowed is not None:
            params["allowed_devices"] = list(allowed)
        result = report_data.sla(request.organization, start, end, params)
        return Response({"policy": policy.name, "target_pct": policy.target_pct, "from": start, "to": end,
                         "summary": dict(result["summary"]), "columns": result["columns"], "rows": result["rows"]})

    def create(self, request, *args, **kwargs):
        if allowed_device_ids(request) is not None:
            return Response(status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)
