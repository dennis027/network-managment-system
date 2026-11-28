from datetime import timedelta

from django.db.models import Sum
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.tenancy import OrgPermission
from apps.devices.models import Device

from .models import FlowSummary, FlowTalker


class FlowTopView(APIView):
    """Top talkers over a window. ?kind=src|dst|app&minutes=60[&device=<uuid>]&limit=20"""

    permission_classes = [OrgPermission]

    def get(self, request):
        from apps.billing.limits import require_feature

        org = request.organization
        require_feature(org, "flows")
        kind = request.query_params.get("kind", "src")
        if kind not in ("src", "dst", "app"):
            return Response({"detail": "kind must be src, dst or app"}, status=400)
        minutes = max(1, min(int(request.query_params.get("minutes", 60)), 60 * 24 * 7))
        limit = max(1, min(int(request.query_params.get("limit", 20)), 200))
        since = timezone.now() - timedelta(minutes=minutes)
        qs = FlowTalker.objects.filter(organization=org, kind=kind, bucket__gte=since)
        summary = FlowSummary.objects.filter(organization=org, bucket__gte=since)
        device_id = request.query_params.get("device")
        if device_id:
            if not Device.objects.filter(organization=org, pk=device_id).exists():
                return Response({"detail": "Unknown device"}, status=404)
            qs, summary = qs.filter(device_id=device_id), summary.filter(device_id=device_id)
        top = qs.values("key").annotate(bytes=Sum("bytes"), packets=Sum("packets")).order_by("-bytes")[:limit]
        totals = summary.aggregate(bytes=Sum("bytes"), packets=Sum("packets"), flows=Sum("flows"))
        series = list(summary.values("bucket").annotate(bytes=Sum("bytes")).order_by("bucket"))
        return Response({
            "kind": kind, "minutes": minutes, "totals": totals, "top": list(top),
            "series": [[s["bucket"], s["bytes"] * 8 / 60] for s in series],  # bits/s per minute
        })
