import secrets
from datetime import timedelta, timezone as dt_timezone

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.tenancy import OrgPermission, allowed_device_ids
from apps.devices.models import Device, DeviceEvent, Interface
from apps.devices.serializers import DeviceEventSerializer

from .models import MetricRollup, MetricSample

RAW_MAX_RANGE = timedelta(days=2)
MAX_POINTS = 5000


def _parse_time(value, default):
    if not value:
        return default
    dt = parse_datetime(value)
    if dt is None:
        raise ValueError(f"Invalid datetime: {value}")
    return dt if dt.tzinfo else dt.replace(tzinfo=dt_timezone.utc)


class MetricsView(APIView):
    """Time series for one device (and optionally one interface).

    `resolution=auto` returns raw samples for ranges ≤ 2 days, otherwise hourly rollups (avg/min/max).
    """

    permission_classes = [OrgPermission]
    customer_ok = True

    @extend_schema(
        parameters=[
            OpenApiParameter("device", str, required=True),
            OpenApiParameter("name", str, required=True, description="Comma-separated metric names, e.g. cpu.load_pct,mem.used_pct"),
            OpenApiParameter("interface", int),
            OpenApiParameter("from", str, description="ISO 8601; default now-6h"),
            OpenApiParameter("to", str, description="ISO 8601; default now"),
            OpenApiParameter("resolution", str, enum=["auto", "raw", "hour"]),
        ]
    )
    def get(self, request):
        org = request.organization
        device = Device.objects.filter(organization=org, pk=request.query_params.get("device")).first() if request.query_params.get("device") else None
        allowed = allowed_device_ids(request)
        if device is None or (allowed is not None and device.pk not in allowed):
            return Response({"detail": "Unknown device"}, status=status.HTTP_404_NOT_FOUND)
        names = [n.strip() for n in request.query_params.get("name", "").split(",") if n.strip()][:10]
        if not names:
            return Response({"detail": "name is required"}, status=status.HTTP_400_BAD_REQUEST)
        interface = None
        if request.query_params.get("interface"):
            interface = Interface.objects.filter(device=device, pk=request.query_params["interface"]).first()
            if interface is None:
                return Response({"detail": "Unknown interface"}, status=status.HTTP_404_NOT_FOUND)
        now = timezone.now()
        try:
            end = _parse_time(request.query_params.get("to"), now)
            start = _parse_time(request.query_params.get("from"), end - timedelta(hours=6))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if start >= end:
            return Response({"detail": "from must be before to"}, status=status.HTTP_400_BAD_REQUEST)
        resolution = request.query_params.get("resolution", "auto")
        if resolution == "auto":
            resolution = "raw" if end - start <= RAW_MAX_RANGE else "hour"

        series = []
        for name in names:
            if resolution == "raw":
                qs = MetricSample.objects.filter(device=device, interface=interface, name=name, ts__gte=start, ts__lte=end)
                points = [[ts.isoformat(), v] for ts, v in qs.order_by("ts").values_list("ts", "value")[:MAX_POINTS]]
            else:
                qs = MetricRollup.objects.filter(device=device, interface=interface, name=name, bucket__gte=start, bucket__lte=end)
                points = [
                    [b.isoformat(), avg, mn, mx]
                    for b, avg, mn, mx in qs.order_by("bucket").values_list("bucket", "avg", "min", "max")[:MAX_POINTS]
                ]
            series.append({"name": name, "points": points})
        return Response(
            {
                "device": str(device.pk),
                "interface": interface.pk if interface else None,
                "resolution": resolution,
                "from": start,
                "to": end,
                "series": series,
            }
        )


class DashboardSummaryView(APIView):
    """NOC headline numbers for the active organisation, computed from current state (no metric scans)."""

    permission_classes = [OrgPermission]
    customer_ok = True

    def get(self, request):
        org = request.organization
        devices = Device.objects.filter(organization=org)
        allowed = allowed_device_ids(request)
        if allowed is not None:
            devices = devices.filter(pk__in=allowed)
        counts = devices.aggregate(
            total=Count("pk"),
            up=Count("pk", filter=Q(status=Device.Status.UP)),
            warning=Count("pk", filter=Q(status=Device.Status.WARNING)),
            down=Count("pk", filter=Q(status=Device.Status.DOWN)),
            unknown=Count("pk", filter=Q(status=Device.Status.UNKNOWN)),
            paused=Count("pk", filter=Q(status=Device.Status.PAUSED)),
        )
        latest = list(devices.exclude(status__in=[Device.Status.DOWN, Device.Status.PAUSED]).values_list("latest", flat=True))

        def avg(key):
            vals = [l[key] for l in latest if isinstance(l, dict) and isinstance(l.get(key), (int, float))]
            return round(sum(vals) / len(vals), 2) if vals else None

        def total(key):
            return sum(l.get(key, 0) or 0 for l in latest if isinstance(l, dict))

        interfaces = Interface.objects.filter(organization=org, device__in=devices, device__status__in=[Device.Status.UP, Device.Status.WARNING])
        uplink = interfaces.filter(is_uplink=True).aggregate(inb=Sum("in_bps"), outb=Sum("out_bps"))
        top = interfaces.exclude(in_bps__isnull=True).order_by("-in_bps")[:10]
        open_incidents = None
        from apps.alerts.models import Incident

        inc = Incident.objects.filter(organization=org, device__in=devices).exclude(status="resolved")
        open_incidents = {"total": inc.count(), "critical": inc.filter(severity="critical").count(), "unacknowledged": inc.filter(status="open").count()}
        events = DeviceEvent.objects.filter(organization=org, device__in=devices).select_related("device", "interface")[:15]
        return Response(
            {
                "devices": counts,
                "network": {
                    "uplink_in_bps": uplink["inb"],
                    "uplink_out_bps": uplink["outb"],
                    "avg_latency_ms": avg("icmp.rtt_avg_ms"),
                    "avg_packet_loss_pct": avg("icmp.loss_pct"),
                    "avg_cpu_pct": avg("cpu.load_pct"),
                    "avg_memory_pct": avg("mem.used_pct"),
                },
                "sessions": {
                    "ppp_active": int(total("ppp.active_sessions")),
                    "pppoe_active": int(total("ppp.pppoe_sessions")),
                    "vpn_active": int(total("ppp.l2tp_sessions") + total("ppp.pptp_sessions") + total("ppp.ovpn_sessions") + total("wireguard.peers_active")),
                    "wireless_clients": int(total("wireless.clients")),
                    "dhcp_leases": int(total("dhcp.bound_leases")),
                },
                "top_interfaces": [
                    {
                        "id": i.pk, "device": str(i.device_id), "device_name": i.device.name, "name": i.name,
                        "in_bps": i.in_bps, "out_bps": i.out_bps, "utilization_pct": i.utilization_pct,
                    }
                    for i in top.select_related("device")
                ],
                "recent_events": DeviceEventSerializer(events, many=True).data,
                "incidents": open_incidents,
                "generated_at": timezone.now(),
            }
        )


class RealtimeTicketView(APIView):
    permission_classes = [OrgPermission]

    def post(self, request):
        ticket = secrets.token_urlsafe(32)
        cache.set(f"ws-ticket:{ticket}", {"user": str(request.user.pk), "org": str(request.organization.pk)}, settings.WS_TICKET_TTL)
        return Response({"ticket": ticket, "expires_in": settings.WS_TICKET_TTL, "path": f"/ws/live/?ticket={ticket}"}, status=201)


class HealthView(APIView):
    """Liveness/readiness for load balancers and Docker health checks."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = []

    def get(self, request):
        checks = {}
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT 1")
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "error"
        try:
            cache.set("health-probe", 1, 5)
            checks["cache"] = "ok" if cache.get("health-probe") == 1 else "error"
        except Exception:
            checks["cache"] = "error"
        healthy = all(v == "ok" for v in checks.values())
        return Response({"status": "ok" if healthy else "degraded", **checks}, status=200 if healthy else 503)


class WorkerHealthView(APIView):
    """Age of the last heartbeat processed on each Celery queue."""

    def get(self, request):
        from .tasks import QUEUES

        now = timezone.now()
        out = {}
        for queue in QUEUES:
            raw = cache.get(f"worker-heartbeat:{queue}")
            age = (now - parse_datetime(raw)).total_seconds() if raw else None
            out[queue] = {"last_heartbeat": raw, "age_seconds": round(age, 1) if age is not None else None,
                          "status": "ok" if age is not None and age < 120 else "stale"}
        return Response(out)
