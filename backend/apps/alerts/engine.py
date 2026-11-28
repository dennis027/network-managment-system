"""Alert engine.

Inputs
  * every DeviceEvent (handle_event): status changes drive `device_status` rules; any kind can drive `event` rules
  * a once-a-minute sweep (evaluate_metric_rules) for `metric` rules over current device/interface values
  * a once-a-minute sweep (housekeeping) for escalation, repeats and auto-resolution

Behaviour
  * one open incident per (rule, device, interface) fingerprint; recurrences bump `occurrences`, no re-notify
  * opened inside a maintenance window → suppressed (recorded, never notified)
  * a DOWN device whose outage topology attributes to another DOWN device with an open incident is grouped
    under that incident as a child and not notified separately (one page per outage, not fifty)
"""
import operator as op
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.devices.models import Device, DeviceEvent, Interface

from .models import SEVERITY_RANK, AlertRule, Incident, IncidentActivity, MaintenanceWindow, Notification

OPS = {">": op.gt, ">=": op.ge, "<": op.lt, "<=": op.le}
INTERFACE_METRICS = {"if.in_bps": "in_bps", "if.out_bps": "out_bps", "if.util_pct": "utilization_pct"}


# ------------------------------------------------------------------------------------------ scope helpers
def rule_matches_device(rule: AlertRule, device: Device) -> bool:
    if rule.tags and not set(rule.tags) & set(device.tags or []):
        return False
    if rule.all_devices:
        return True
    if rule.devices.filter(pk=device.pk).exists():
        return True
    if device.site_id and rule.sites.filter(pk=device.site_id).exists():
        return True
    return rule.groups.filter(pk__in=device.groups.values_list("pk", flat=True)).exists()


def in_maintenance(device: Device, at=None) -> bool:
    at = at or timezone.now()
    windows = MaintenanceWindow.objects.filter(organization_id=device.organization_id, starts_at__lte=at, ends_at__gt=at)
    cond = Q(all_devices=True) | Q(devices=device) | Q(groups__in=device.groups.all())
    if device.site_id:
        cond |= Q(sites=device.site_id)
    return windows.filter(cond).exists()


# ------------------------------------------------------------------------------------------ incidents
def _fingerprint(rule, device, interface=None):
    return f"{rule.pk}:{device.pk}:{interface.pk if interface else ''}"


def _active(fingerprint):
    return Incident.objects.filter(fingerprint=fingerprint).exclude(status=Incident.Status.RESOLVED).first()


def _grouping_parent(device):
    """If topology says this DOWN device is unreachable behind another DOWN device, return that device's
    open incident."""
    if device.status != Device.Status.DOWN:
        return None
    from apps.network import topology

    graph = topology.build(device.organization)
    me = next((n for n in graph["nodes"] if n["id"] == str(device.pk)), None)
    if not me or not me["impacted_by"]:
        return None
    return Incident.objects.filter(device_id=me["impacted_by"]).exclude(status=Incident.Status.RESOLVED).order_by("-first_seen").first()


@transaction.atomic
def open_incident(rule, device, title, detail="", interface=None, severity=None, now=None):
    now = now or timezone.now()
    fp = _fingerprint(rule, device, interface)
    existing = _active(fp)
    if existing:
        existing.last_seen, existing.occurrences = now, existing.occurrences + 1
        existing.detail = detail or existing.detail
        existing.save(update_fields=["last_seen", "occurrences", "detail", "updated_at"])
        IncidentActivity.objects.create(incident=existing, action="recurred", message=title[:300])
        return existing, False
    incident = Incident.objects.create(
        organization_id=device.organization_id, rule=rule, device=device, interface=interface, fingerprint=fp,
        severity=severity or rule.severity, title=title[:300], detail=detail, first_seen=now, last_seen=now,
        suppressed=in_maintenance(device, now),
    )
    IncidentActivity.objects.create(incident=incident, action="opened", message=detail[:1000])
    parent = _grouping_parent(device)
    if parent and parent.pk != incident.pk:
        incident.parent = parent
        incident.save(update_fields=["parent"])
        IncidentActivity.objects.create(incident=incident, action="grouped", message=f"Grouped under #{parent.pk}: {parent.title}"[:300])
    _broadcast(incident, "incident.opened")
    if not incident.suppressed and incident.parent_id is None:
        transaction.on_commit(lambda: notify(incident, list(rule.channels.all()), "opened"))
    elif incident.suppressed:
        IncidentActivity.objects.create(incident=incident, action="suppressed", message="Opened during a maintenance window")
    return incident, True


@transaction.atomic
def resolve(incident, user=None, message="", now=None):
    if incident.status == Incident.Status.RESOLVED:
        return incident
    incident.status, incident.resolved_at, incident.resolved_by = Incident.Status.RESOLVED, now or timezone.now(), user
    incident.save(update_fields=["status", "resolved_at", "resolved_by", "updated_at"])
    IncidentActivity.objects.create(incident=incident, actor=user, action="resolved", message=message or ("auto-resolved" if user is None else ""))
    _broadcast(incident, "incident.resolved")
    if incident.last_notified_at and not incident.suppressed and incident.rule_id:
        rule = incident.rule
        transaction.on_commit(lambda: notify(incident, list(rule.channels.all()), "resolved"))
    for child in incident.children.exclude(status=Incident.Status.RESOLVED):
        if child.device and child.device.status != Device.Status.DOWN:
            resolve(child, user, f"Parent #{incident.pk} resolved")
    return incident


def acknowledge(incident, user, message=""):
    if incident.status != Incident.Status.OPEN:
        return incident
    incident.status, incident.acknowledged_at, incident.acknowledged_by = Incident.Status.ACKNOWLEDGED, timezone.now(), user
    incident.save(update_fields=["status", "acknowledged_at", "acknowledged_by", "updated_at"])
    IncidentActivity.objects.create(incident=incident, actor=user, action="acknowledged", message=message)
    _broadcast(incident, "incident.acknowledged")
    return incident


def _broadcast(incident, event):
    from apps.monitoring.realtime import broadcast

    broadcast(incident.organization_id, event, {
        "id": incident.pk, "title": incident.title, "severity": incident.severity, "status": incident.status,
        "device": str(incident.device_id) if incident.device_id else None, "parent": incident.parent_id,
    })


def notify(incident, channels, reason):
    from .tasks import deliver

    sent = False
    for ch in channels:
        if not ch.enabled or (reason != "resolved" and SEVERITY_RANK[incident.severity] < SEVERITY_RANK[ch.min_severity]):
            continue
        n = Notification.objects.create(organization_id=incident.organization_id, incident=incident, channel=ch, reason=reason)
        deliver.delay(n.pk)
        sent = True
    if sent and reason != "resolved":
        Incident.objects.filter(pk=incident.pk).update(last_notified_at=timezone.now())
        IncidentActivity.objects.create(incident=incident, action="notified", message=f"{reason}: {', '.join(c.name for c in channels)}"[:300])


# ------------------------------------------------------------------------------------------ inputs
def handle_event(event: DeviceEvent):
    device = event.device
    rules = AlertRule.objects.filter(organization_id=event.organization_id, enabled=True)
    if event.kind == DeviceEvent.Kind.STATUS_CHANGE:
        new_status = event.data.get("to")
        for rule in rules.filter(trigger=AlertRule.Trigger.DEVICE_STATUS):
            if not rule_matches_device(rule, device):
                continue
            if new_status in (rule.statuses or ["down"]):
                severity = "critical" if new_status == "down" else rule.severity
                open_incident(rule, device, f"{device.name} is {new_status.upper()}", event.message, severity=max(
                    (severity, rule.severity), key=SEVERITY_RANK.get))
            else:
                active = _active(_fingerprint(rule, device))
                if active:
                    resolve(active, message=f"Device is {new_status}")
    for rule in rules.filter(trigger=AlertRule.Trigger.EVENT):
        if event.kind in (rule.event_kinds or []) and rule_matches_device(rule, device):
            open_incident(rule, device, event.message, event.message, interface=event.interface,
                          severity=max((rule.severity, event.severity), key=SEVERITY_RANK.get))
    # Recovery events close the matching event incidents.
    recoveries = {"link_up": "link_down", "check_recovered": "check_failed", "poll_recovered": "poll_error"}
    if event.kind in recoveries:
        for rule in rules.filter(trigger=AlertRule.Trigger.EVENT):
            if recoveries[event.kind] in (rule.event_kinds or []):
                active = _active(_fingerprint(rule, device, event.interface))
                if active:
                    resolve(active, message=event.message)


def _metric_values(rule, device):
    """Yield (interface_or_None, value) pairs for the rule's metric."""
    if rule.metric in INTERFACE_METRICS:
        attr = INTERFACE_METRICS[rule.metric]
        for iface in Interface.objects.filter(device=device, monitored=True).exclude(**{f"{attr}__isnull": True}):
            yield iface, getattr(iface, attr)
    else:
        value = (device.latest or {}).get(rule.metric)
        if isinstance(value, (int, float)):
            yield None, float(value)


def evaluate_metric_rules(now=None):
    now = now or timezone.now()
    fired = 0
    for rule in AlertRule.objects.filter(enabled=True, trigger=AlertRule.Trigger.METRIC, organization__is_active=True).exclude(threshold=None):
        cmp = OPS[rule.operator]
        devices = Device.objects.filter(organization_id=rule.organization_id, monitoring_enabled=True).exclude(status=Device.Status.DOWN)
        for device in devices:
            if not rule_matches_device(rule, device):
                continue
            for iface, value in _metric_values(rule, device):
                key = f"alert-breach:{_fingerprint(rule, device, iface)}"
                if cmp(value, rule.threshold):
                    count = (cache.get(key) or 0) + 1
                    cache.set(key, count, 3600)
                    if count >= rule.for_cycles:
                        where = f"{device.name}" + (f" {iface.name}" if iface else "")
                        _, created = open_incident(rule, device, f"{where}: {rule.metric} {value:.1f} {rule.operator} {rule.threshold:g}",
                                                   f"{rule.name}: {rule.metric} = {value:.2f} (threshold {rule.operator} {rule.threshold:g}) for {count} evaluation(s)",
                                                   interface=iface)
                        fired += int(created)
                else:
                    cache.delete(key)
                    active = _active(_fingerprint(rule, device, iface))
                    if active:
                        resolve(active, message=f"{rule.metric} back to {value:.2f}")
    return fired


def housekeeping(now=None):
    now = now or timezone.now()
    active = Incident.objects.filter(status=Incident.Status.OPEN, suppressed=False, parent__isnull=True, rule__isnull=False).select_related("rule", "device")
    for inc in active:
        rule = inc.rule
        if rule.escalate_after_minutes and not inc.escalated_at and now - inc.first_seen >= timedelta(minutes=rule.escalate_after_minutes):
            inc.escalated_at = now
            inc.save(update_fields=["escalated_at"])
            IncidentActivity.objects.create(incident=inc, action="escalated", message=f"Unacknowledged for {rule.escalate_after_minutes} min")
            notify(inc, list(rule.escalation_channels.all()) or list(rule.channels.all()), "escalation")
        elif rule.repeat_minutes and inc.last_notified_at and now - inc.last_notified_at >= timedelta(minutes=rule.repeat_minutes):
            notify(inc, list(rule.channels.all()), "repeat")
    # event incidents close themselves after a quiet period
    for inc in Incident.objects.filter(rule__trigger=AlertRule.Trigger.EVENT).exclude(status=Incident.Status.RESOLVED).select_related("rule"):
        if now - inc.last_seen >= timedelta(minutes=inc.rule.auto_resolve_minutes):
            resolve(inc, message=f"No recurrence for {inc.rule.auto_resolve_minutes} min")
