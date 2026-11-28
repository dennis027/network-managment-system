import random
from datetime import timedelta

from django.utils import timezone

from apps.monitoring.models import Collector, PollState

from .models import Device, DeviceEvent


def wanted_collectors(device: Device) -> set:
    profile = device.monitoring_profile
    wanted = set()
    if not device.monitoring_enabled:
        return wanted
    if profile.icmp_enabled:
        wanted.add(Collector.ICMP)
    if profile.snmp_enabled and device.snmp_credential_id:
        wanted.add(Collector.SNMP)
    if profile.routeros_enabled and device.routeros_credential_id:
        wanted.add(Collector.ROUTEROS)
    if profile.config_enabled and device.ssh_credential_id:
        wanted.add(Collector.CONFIG)
    return wanted


def sync_poll_states(device: Device) -> None:
    """Create/enable/disable PollState rows to match the device's profile and credentials.
    New schedules start within a few seconds, spread with jitter."""
    wanted = wanted_collectors(device)
    now = timezone.now()
    existing = {ps.collector: ps for ps in PollState.objects.filter(device=device)}
    for collector in Collector.values:
        ps = existing.get(collector)
        if collector in wanted:
            if ps is None:
                PollState.objects.create(
                    device=device, collector=collector, next_due=now + timedelta(seconds=random.uniform(0, 5))
                )
            elif not ps.enabled:
                ps.enabled, ps.next_due, ps.consecutive_failures = True, now, 0
                ps.save(update_fields=["enabled", "next_due", "consecutive_failures"])
        elif ps is not None and ps.enabled:
            ps.enabled = False
            ps.save(update_fields=["enabled"])
    if not device.monitoring_enabled and device.status != Device.Status.PAUSED:
        device.status = Device.Status.PAUSED
        device.status_changed_at = now
        device.save(update_fields=["status", "status_changed_at"])
    elif device.monitoring_enabled and device.status == Device.Status.PAUSED:
        device.status = Device.Status.UNKNOWN
        device.status_changed_at = now
        device.save(update_fields=["status", "status_changed_at"])


def add_event(device, kind, message, *, severity=DeviceEvent.Severity.INFO, interface=None, data=None):
    from apps.monitoring.realtime import broadcast

    event = DeviceEvent.objects.create(
        organization_id=device.organization_id,
        device=device,
        interface=interface,
        kind=kind,
        severity=severity,
        message=message[:300],
        data=data or {},
    )
    try:
        from apps.alerts.engine import handle_event

        handle_event(event)
    except Exception:  # alerting must never break monitoring ingestion
        import logging

        logging.getLogger(__name__).exception("alert engine failed for event %s", event.pk)
    broadcast(
        device.organization_id,
        "device.event",
        {
            "id": event.pk,
            "device": str(device.pk),
            "device_name": device.name,
            "kind": kind,
            "severity": severity,
            "message": event.message,
            "created_at": event.created_at.isoformat(),
        },
    )
    return event
