"""Report datasets computed from rollups (closed hours) + raw samples (the still-open tail).

Every function returns {"title", "summary": [(label, value)], "columns": [...], "rows": [[...]], "charts": {...}}
so PDF and CSV rendering is generic.
"""
from collections import defaultdict
from datetime import timedelta

from django.db.models import Avg, Count, Max, Min, Q, Sum

from apps.alerts.models import Incident
from apps.devices.models import Device, DeviceEvent, Interface
from apps.monitoring.models import MetricRollup, MetricSample, RollupCursor
from apps.network.models import PPPSession


def scoped_devices(org, params):
    qs = Device.objects.filter(organization=org)
    if params.get("devices"):
        qs = qs.filter(pk__in=params["devices"])
    if params.get("group"):
        qs = qs.filter(groups=params["group"])
    if params.get("site"):
        qs = qs.filter(site=params["site"])
    if params.get("allowed_devices") is not None:  # customer-portal restriction
        qs = qs.filter(pk__in=params["allowed_devices"])
    return qs.distinct().order_by("name")


def _split(start, end):
    """(rollup_end): rollups cover [start, rollup_end), raw samples cover [rollup_end, end)."""
    cursor = RollupCursor.objects.filter(key="hourly").first()
    closed = cursor.last_bucket + timedelta(hours=1) if cursor else start
    return max(start, min(closed, end))


def stats(name, start, end, devices=None, interfaces=None, group_by="device_id"):
    """{key: {"sum", "count", "min", "max", "avg"}} combining rollups and raw samples."""
    mid = _split(start, end)
    flt = Q(name=name)
    if devices is not None:
        flt &= Q(device__in=devices)
    if interfaces is not None:
        flt &= Q(interface__in=interfaces)
    out = defaultdict(lambda: {"sum": 0.0, "count": 0, "min": None, "max": None})

    def merge(key, s, c, mn, mx):
        o = out[key]
        o["sum"] += s or 0
        o["count"] += c or 0
        o["min"] = mn if o["min"] is None else (min(o["min"], mn) if mn is not None else o["min"])
        o["max"] = mx if o["max"] is None else (max(o["max"], mx) if mx is not None else o["max"])

    roll = MetricRollup.objects.filter(flt, bucket__gte=start, bucket__lt=mid).values(group_by).annotate(
        s=Sum("avg"), c=Sum("count"), mn=Min("min"), mx=Max("max"), n=Count("id"))
    for r in roll:
        # rollup avg×count reconstructs the raw sum
        merge(r[group_by], None, None, r["mn"], r["mx"])
    for r in MetricRollup.objects.filter(flt, bucket__gte=start, bucket__lt=mid).values(group_by, "avg", "count"):
        out[r[group_by]]["sum"] += r["avg"] * r["count"]
        out[r[group_by]]["count"] += r["count"]
    raw = MetricSample.objects.filter(flt, ts__gte=mid, ts__lt=end).values(group_by).annotate(
        s=Sum("value"), c=Count("id"), mn=Min("value"), mx=Max("value"))
    for r in raw:
        merge(r[group_by], r["s"], r["c"], r["mn"], r["mx"])
    for o in out.values():
        o["avg"] = o["sum"] / o["count"] if o["count"] else None
    return out


def _fmt_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000:
            return f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} PB"


def _fmt_bps(n):
    return _fmt_bytes((n or 0)).replace("B", "bit/s") if n is not None else "—"


def _dur(seconds):
    seconds = int(seconds or 0)
    h, m = divmod(seconds // 60, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def availability(org, start, end, params):
    devices = list(scoped_devices(org, params))
    avail = stats("icmp.available", start, end, devices)
    period_min = (end - start).total_seconds() / 60
    reboots = dict(DeviceEvent.objects.filter(device__in=devices, kind="reboot", created_at__gte=start, created_at__lt=end)
                   .values_list("device_id").annotate(c=Count("id")))
    outages = dict(Incident.objects.filter(device__in=devices, first_seen__gte=start, first_seen__lt=end, title__icontains="is DOWN")
                   .values_list("device_id").annotate(c=Count("id")))
    rows, total_up = [], []
    for d in devices:
        a = avail.get(d.pk)
        pct = a["avg"] * 100 if a and a["count"] else None
        if pct is not None:
            total_up.append(pct)
        rows.append([d.name, d.management_ip, f"{pct:.3f}%" if pct is not None else "no data",
                     _dur((1 - pct / 100) * period_min * 60) if pct is not None else "—", outages.get(d.pk, 0), reboots.get(d.pk, 0)])
    overall = sum(total_up) / len(total_up) if total_up else None
    return {
        "title": "Network availability & device uptime",
        "summary": [("Devices", len(devices)), ("Average availability", f"{overall:.3f}%" if overall is not None else "no data"),
                    ("Devices below 99.9%", sum(1 for p in total_up if p < 99.9)), ("Reboots", sum(reboots.values()))],
        "columns": ["Device", "IP", "Availability", "Downtime", "Outages", "Reboots"],
        "rows": sorted(rows, key=lambda r: float(r[2].rstrip("%")) if r[2].endswith("%") else 101),
        "raw": {"availability": {str(d.pk): (avail[d.pk]["avg"] * 100 if d.pk in avail and avail[d.pk]["count"] else None) for d in devices}},
    }


def bandwidth(org, start, end, params, customer_only=False):
    devices = list(scoped_devices(org, params))
    ifaces = Interface.objects.filter(device__in=devices)
    if customer_only:
        ifaces = ifaces.filter(Q(if_type="simple-queue") | Q(if_type__in=["pppoe-in", "ppp"]) | Q(name__startswith="<pppoe-"))
    ifaces = {i.pk: i for i in ifaces.select_related("device")}
    inb = stats("if.in_bytes", start, end, interfaces=list(ifaces), group_by="interface_id")
    outb = stats("if.out_bytes", start, end, interfaces=list(ifaces), group_by="interface_id")
    peak_in = stats("if.in_bps", start, end, interfaces=list(ifaces), group_by="interface_id")
    peak_out = stats("if.out_bps", start, end, interfaces=list(ifaces), group_by="interface_id")
    rows = []
    for pk, i in ifaces.items():
        total = (inb.get(pk, {}).get("sum") or 0) + (outb.get(pk, {}).get("sum") or 0)
        if not total:
            continue
        rows.append([i.device.name, i.name, i.description[:40], _fmt_bytes(inb.get(pk, {}).get("sum")), _fmt_bytes(outb.get(pk, {}).get("sum")),
                     _fmt_bytes(total), _fmt_bps(peak_in.get(pk, {}).get("max")), _fmt_bps(peak_out.get(pk, {}).get("max")), total])
    rows.sort(key=lambda r: r[-1], reverse=True)
    total_all = sum(r[-1] for r in rows)
    # Peak traffic hour across uplinks (or all interfaces if none marked)
    uplinks = [pk for pk, i in ifaces.items() if i.is_uplink] or list(ifaces)
    hourly = (MetricRollup.objects.filter(interface__in=uplinks, name__in=["if.in_bps", "if.out_bps"], bucket__gte=start, bucket__lt=end)
              .values("bucket").annotate(total=Sum("avg")).order_by("-total"))
    peak = hourly.first()
    title = "Per-customer data usage" if customer_only else "Bandwidth consumption"
    return {
        "title": title,
        "summary": [("Interfaces with traffic", len(rows)), ("Total transferred", _fmt_bytes(total_all)),
                    ("Peak hour (uplinks)", f"{peak['bucket']:%Y-%m-%d %H:00} UTC ({_fmt_bps(peak['total'])})" if peak else "no data")],
        "columns": ["Device", "Interface" if not customer_only else "Customer", "Description", "In", "Out", "Total", "Peak in", "Peak out"],
        "rows": [r[:-1] for r in rows[:500]],
    }


def resources(org, start, end, params):
    devices = list(scoped_devices(org, params))
    cpu, mem, temp = (stats(n, start, end, devices) for n in ("cpu.load_pct", "mem.used_pct", "temperature.c"))

    def f(s, k, suffix="%"):
        return f"{s[k]:.1f}{suffix}" if s and s.get(k) is not None else "—"

    rows = [[d.name, f(cpu.get(d.pk), "avg"), f(cpu.get(d.pk), "max"), f(mem.get(d.pk), "avg"), f(mem.get(d.pk), "max"),
             f(temp.get(d.pk), "max", "°C")] for d in devices]
    hot = sum(1 for d in devices if cpu.get(d.pk) and (cpu[d.pk]["max"] or 0) >= 90)
    return {"title": "CPU, memory & temperature", "summary": [("Devices", len(devices)), ("Devices that peaked ≥ 90% CPU", hot)],
            "columns": ["Device", "CPU avg", "CPU max", "Memory avg", "Memory max", "Temp max"], "rows": rows}


def interfaces(org, start, end, params):
    devices = list(scoped_devices(org, params))
    ifaces = {i.pk: i for i in Interface.objects.filter(device__in=devices, monitored=True).exclude(if_type="simple-queue").select_related("device")}
    util = stats("if.util_pct", start, end, interfaces=list(ifaces), group_by="interface_id")
    errs = stats("if.in_errors", start, end, interfaces=list(ifaces), group_by="interface_id")
    rows = []
    for pk, i in ifaces.items():
        u = util.get(pk)
        if not u or u["avg"] is None:
            continue
        rows.append([i.device.name, i.name, _fmt_bps(i.speed_bps) if i.speed_bps else "—", f"{u['avg']:.1f}%", f"{u['max']:.1f}%", int(errs.get(pk, {}).get("sum") or 0)])
    rows.sort(key=lambda r: float(r[4].rstrip("%")), reverse=True)
    return {"title": "Interface utilisation", "summary": [("Interfaces", len(rows)), ("Interfaces that peaked ≥ 90%", sum(1 for r in rows if float(r[4].rstrip('%')) >= 90))],
            "columns": ["Device", "Interface", "Speed", "Avg utilisation", "Peak utilisation", "Input errors"], "rows": rows[:500]}


def vpn(org, start, end, params):
    devices = list(scoped_devices(org, params))
    sessions = PPPSession.objects.filter(device__in=devices, started_at__lt=end).filter(Q(ended_at__isnull=True) | Q(ended_at__gte=start))
    per_user = defaultdict(lambda: {"service": "", "sessions": 0, "seconds": 0})
    by_service = defaultdict(int)
    for s in sessions:
        a, b = max(s.started_at, start), min(s.ended_at or end, end)
        secs = max(0, (b - a).total_seconds())
        u = per_user[(s.name, s.service)]
        u["service"], u["sessions"], u["seconds"] = s.service, u["sessions"] + 1, u["seconds"] + secs
        by_service[s.service] += 1
    peak = stats("ppp.active_sessions", start, end, devices)
    peak_total = sum((v["max"] or 0) for v in peak.values())
    rows = sorted(([name, v["service"], v["sessions"], _dur(v["seconds"])] for (name, _), v in per_user.items()), key=lambda r: r[2], reverse=True)
    return {"title": "VPN & PPPoE usage",
            "summary": [("Users", len(per_user)), ("Sessions", sum(by_service.values())), ("Peak concurrent sessions", int(peak_total))]
            + [(f"{k.upper()} sessions", v) for k, v in sorted(by_service.items())],
            "columns": ["User", "Service", "Sessions", "Connected time"], "rows": rows[:1000]}


def incidents(org, start, end, params):
    devices = list(scoped_devices(org, params))
    qs = Incident.objects.filter(organization=org, first_seen__gte=start, first_seen__lt=end).filter(Q(device__in=devices) | Q(device__isnull=True)).select_related("device")
    rows, ack, res = [], [], []
    for i in qs.order_by("first_seen"):
        if i.acknowledged_at:
            ack.append((i.acknowledged_at - i.first_seen).total_seconds())
        if i.resolved_at:
            res.append((i.resolved_at - i.first_seen).total_seconds())
        rows.append([f"{i.first_seen:%Y-%m-%d %H:%M}", i.severity, i.device.name if i.device else "—", i.title[:80], i.status,
                     _dur(((i.resolved_at or end) - i.first_seen).total_seconds())])
    mean = lambda xs: _dur(sum(xs) / len(xs)) if xs else "—"  # noqa: E731
    sev = defaultdict(int)
    for r in rows:
        sev[r[1]] += 1
    return {"title": "Incidents & alert history",
            "summary": [("Incidents", len(rows)), ("Critical", sev["critical"]), ("Warning", sev["warning"]),
                        ("Mean time to acknowledge", mean(ack)), ("Mean time to resolve", mean(res))],
            "columns": ["Opened (UTC)", "Severity", "Device", "Title", "Status", "Duration"], "rows": rows}


def sla(org, start, end, params):
    from apps.billing.models import SlaPolicy

    policy = SlaPolicy.objects.filter(organization=org, pk=params.get("sla_policy")).first() if params.get("sla_policy") else None
    target = policy.target_pct if policy else float(params.get("target_pct", 99.9))
    scope = dict(params)
    if policy:
        scope["devices"] = [str(pk) for pk in policy.device_ids()]
    base = availability(org, start, end, scope)
    rows, met = [], 0
    for r in base["rows"]:
        pct = float(r[2].rstrip("%")) if r[2].endswith("%") else None
        ok = pct is not None and pct >= target
        met += ok
        rows.append(r[:4] + [f"{target}%", "MET" if ok else ("BREACHED" if pct is not None else "no data")])
    return {"title": f"SLA compliance{' — ' + policy.name if policy else ''}",
            "summary": [("Target", f"{target}%"), ("Devices", len(rows)), ("Met", met), ("Breached", sum(1 for r in rows if r[-1] == "BREACHED"))]
            + base["summary"][1:2],
            "columns": ["Device", "IP", "Availability", "Downtime", "Target", "Result"], "rows": rows}


def monthly(org, start, end, params):
    sections = [availability(org, start, end, params), bandwidth(org, start, end, params), resources(org, start, end, params),
                incidents(org, start, end, params), vpn(org, start, end, params)]
    summary = []
    for s in sections:
        summary += [(f"{s['title'].split(' ')[0]} · {k}", v) for k, v in s["summary"][:3]]
    return {"title": "Monthly network performance", "summary": summary, "sections": sections,
            "columns": sections[0]["columns"], "rows": sections[0]["rows"]}


BUILDERS = {
    "availability": availability, "bandwidth": bandwidth, "resources": resources, "interfaces": interfaces, "vpn": vpn,
    "incidents": incidents, "sla": sla, "monthly": monthly,
    "customers": lambda org, s, e, p: bandwidth(org, s, e, p, customer_only=True),
}
