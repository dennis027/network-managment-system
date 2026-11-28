"""Ingestion: turn collector readings into stored metrics, interface state, device status and events.

This is the only module that writes monitoring data, so storage changes (partitioning, TimescaleDB,
remote-write) happen here and nowhere else.
"""
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from apps.devices.models import Device, DeviceEvent, Interface
from apps.devices.services import add_event

from . import counters, status
from .collectors.base import DeviceReading, PingResult
from .models import Collector, MetricSample, PollState
from .realtime import broadcast

UPTIME_TIMETICKS_WRAP_SECONDS = 2**32 // 100  # SNMP TimeTicks wrap after ~497 days


def write_samples(device, rows, ts):
    """rows: iterable of (name, value, interface_or_None)."""
    objs = [
        MetricSample(organization_id=device.organization_id, device=device, interface=iface, name=name, value=float(value), ts=ts)
        for name, value, iface in rows
        if value is not None
    ]
    MetricSample.objects.bulk_create(objs, batch_size=1000)
    return len(objs)


def traffic_source(device) -> str:
    """When RouterOS API is polled, it owns interface traffic; SNMP then only refreshes metadata.
    This prevents two series for the same interface."""
    has_api = PollState.objects.filter(device=device, collector=Collector.ROUTEROS, enabled=True).exists()
    return Collector.ROUTEROS if has_api else Collector.SNMP


# ---------------------------------------------------------------------------------------------------
@transaction.atomic
def ingest_ping(device: Device, result: PingResult, now=None):
    """Row-locked read-merge-write of `latest`: SNMP/API ingestion for the same device may run
    concurrently in another worker, and a stale in-memory copy must never overwrite its metrics."""
    now = now or timezone.now()
    rows = [("icmp.available", 1.0 if result.alive else 0.0, None), ("icmp.loss_pct", result.loss_pct, None)]
    updates = {"icmp.loss_pct": result.loss_pct}
    if result.alive:
        rows += [
            ("icmp.rtt_avg_ms", result.rtt_avg_ms, None),
            ("icmp.rtt_max_ms", result.rtt_max_ms, None),
            ("icmp.jitter_ms", result.jitter_ms, None),
        ]
        updates.update({"icmp.rtt_avg_ms": result.rtt_avg_ms, "icmp.jitter_ms": result.jitter_ms})
    write_samples(device, rows, now)
    locked = Device.objects.select_for_update().get(pk=device.pk)
    locked.latest = {**(locked.latest or {}), **updates, "updated_at": now.isoformat()}
    fields = ["latest", "updated_at"]
    if result.alive:
        locked.last_seen_at = now
        fields.append("last_seen_at")
    locked.save(update_fields=fields)
    device.latest, device.last_seen_at = locked.latest, locked.last_seen_at


# ---------------------------------------------------------------------------------------------------
def _apply_facts(device: Device, source: str, reading: DeviceReading, now):
    facts = reading.facts
    for key in ("sys_object_id", "sys_description", "sys_name"):
        if facts.get(key):
            value = facts[key]
            setattr(device, key, value[:128] if key == "sys_object_id" else value[:255] if key == "sys_name" else value)
    if facts.get("vendor") and device.vendor in (Device.Vendor.UNKNOWN, Device.Vendor.OTHER) and facts["vendor"] in Device.Vendor.values:
        device.vendor = facts["vendor"]
    if facts.get("model") and not device.model:
        device.model = facts["model"][:120]

    new_version = (facts.get("os_version") or "")[:120]
    if new_version and new_version != device.os_version:
        if device.os_version:
            add_event(
                device, DeviceEvent.Kind.VERSION_CHANGE,
                f"{device.name}: software changed {device.os_version} → {new_version}",
                severity=DeviceEvent.Severity.WARNING, data={"from": device.os_version, "to": new_version},
            )
        device.os_version = new_version

    new_serial = (facts.get("serial_number") or "")[:120]
    if new_serial and new_serial != device.serial_number:
        if device.serial_number:
            add_event(
                device, DeviceEvent.Kind.IDENTITY_CHANGE,
                f"{device.name}: serial number changed {device.serial_number} → {new_serial} (hardware swapped or wrong IP?)",
                severity=DeviceEvent.Severity.WARNING, data={"from": device.serial_number, "to": new_serial},
            )
        device.serial_number = new_serial

    if reading.uptime_seconds is not None:
        prev = device.uptime_seconds
        new = reading.uptime_seconds
        wrapped = source == Collector.SNMP and prev is not None and prev > UPTIME_TIMETICKS_WRAP_SECONDS - 86400
        if prev is not None and new + 5 < prev and not wrapped:
            add_event(
                device, DeviceEvent.Kind.REBOOT,
                f"{device.name} restarted (uptime {prev}s → {new}s)",
                severity=DeviceEvent.Severity.WARNING, data={"previous_uptime": prev, "uptime": new, "source": source},
            )
        device.uptime_seconds = new
        device.last_boot_at = now - timedelta(seconds=new)


def _apply_interfaces(device: Device, source: str, reading: DeviceReading, now, rows: list):
    owns_traffic = traffic_source(device) == source
    existing = {i.name: i for i in Interface.objects.filter(device=device)}
    for r in reading.interfaces:
        iface = existing.get(r.name)
        created = iface is None
        if created:
            iface = Interface(organization_id=device.organization_id, device=device, name=r.name[:128])
        iface.if_index = r.if_index if r.if_index is not None else iface.if_index
        iface.description = (r.description or iface.description)[:255]
        iface.if_type = (r.if_type or iface.if_type)[:64]
        iface.mac_address = (r.mac_address or iface.mac_address)[:17]
        if r.speed_bps:
            iface.speed_bps = r.speed_bps
        iface.admin_up = r.admin_up if r.admin_up is not None else iface.admin_up

        if r.oper_up is not None:
            if not created and iface.oper_up is not None and iface.oper_up != r.oper_up:
                iface.last_change_at = now
                if iface.monitored and iface.admin_up is not False:
                    if r.oper_up:
                        kind, sev, verb = DeviceEvent.Kind.LINK_UP, DeviceEvent.Severity.INFO, "up"
                    else:
                        kind, sev, verb = DeviceEvent.Kind.LINK_DOWN, DeviceEvent.Severity.WARNING, "down"
                    add_event(device, kind, f"{device.name}: interface {iface.name} is {verb}", severity=sev, interface=iface)
            iface.oper_up = r.oper_up

        if owns_traffic:
            iface.counter_bits = r.counter_bits
            state = dict(iface.counter_state or {})
            prev = state.get(source) or {}
            elapsed = None
            if prev.get("ts"):
                elapsed = (now - datetime.fromisoformat(prev["ts"])).total_seconds()
            if elapsed is not None:
                rin = counters.bps(prev.get("in"), r.in_octets, elapsed, r.counter_bits, iface.speed_bps)
                rout = counters.bps(prev.get("out"), r.out_octets, elapsed, r.counter_bits, iface.speed_bps)
                iface.in_bps, iface.out_bps = rin.rate, rout.rate
                peak = max(x for x in (rin.rate, rout.rate, -1) if x is not None)
                iface.utilization_pct = counters.utilisation(peak, iface.speed_bps) if peak >= 0 else None
                if iface.monitored:
                    rows.append(("if.in_bps", rin.rate, iface))
                    rows.append(("if.out_bps", rout.rate, iface))
                    # Byte volume per interval (data-usage accounting); same validity as the rate.
                    if rin.rate is not None:
                        rows.append(("if.in_bytes", rin.rate / 8 * elapsed, iface))
                    if rout.rate is not None:
                        rows.append(("if.out_bytes", rout.rate / 8 * elapsed, iface))
                    if iface.utilization_pct is not None:
                        rows.append(("if.util_pct", iface.utilization_pct, iface))
                    err_bits = 32 if source == Collector.SNMP else 64
                    for key, attr in (("in_errors", "in_errors"), ("out_errors", "out_errors"),
                                      ("in_discards", "in_discards"), ("out_discards", "out_discards")):
                        cur, old = getattr(r, attr), prev.get(key)
                        if cur is not None and old is not None:
                            delta = counters.counter_delta(int(old), int(cur), err_bits)
                            if delta is not None:
                                rows.append((f"if.{key}", float(delta), iface))
            state[source] = {
                "in": r.in_octets, "out": r.out_octets, "in_errors": r.in_errors, "out_errors": r.out_errors,
                "in_discards": r.in_discards, "out_discards": r.out_discards, "ts": now.isoformat(),
            }
            iface.counter_state = state
        iface.save()
        existing[iface.name] = iface


@transaction.atomic
def ingest_reading(device: Device, source: str, reading: DeviceReading, now=None):
    now = now or timezone.now()
    device = Device.objects.select_for_update().get(pk=device.pk)
    _apply_facts(device, source, reading, now)
    rows = [(name, value, None) for name, value in reading.metrics.items()]
    _apply_interfaces(device, source, reading, now, rows)
    write_samples(device, rows, now)
    if reading.extra:
        from apps.network.ingest import ingest_extras

        ingest_extras(device, source, reading.extra, now)

    latest = dict(device.latest or {})
    latest.update({k: v for k, v in reading.metrics.items()})
    latest["updated_at"] = now.isoformat()
    device.latest = latest
    device.last_seen_at = now
    # Explicit fields: status columns belong to reevaluate_status() and are never written from here.
    device.save(update_fields=[
        "sys_object_id", "sys_description", "sys_name", "vendor", "model", "os_version", "serial_number",
        "uptime_seconds", "last_boot_at", "latest", "last_seen_at", "updated_at",
    ])
    return device


# ---------------------------------------------------------------------------------------------------
def reevaluate_status(device: Device, now=None):
    now = now or timezone.now()
    device.refresh_from_db()
    polls = [
        status.PollView(ps.collector, ps.enabled, ps.consecutive_failures, ps.last_success_at, ps.last_error)
        for ps in device.poll_states.all()
    ]
    new_status, reasons = status.evaluate(device.monitoring_profile, device.latest or {}, polls, device.monitoring_enabled)
    changed = new_status != device.status
    if changed or reasons != device.status_reasons:
        old = device.status
        device.status, device.status_reasons = new_status, reasons
        fields = ["status", "status_reasons"]
        if changed:
            device.status_changed_at = now
            fields.append("status_changed_at")
        device.save(update_fields=fields)
        if changed and new_status in ("up", "warning", "down"):
            severity = {
                "down": DeviceEvent.Severity.CRITICAL,
                "warning": DeviceEvent.Severity.WARNING,
                "up": DeviceEvent.Severity.INFO,
            }[new_status]
            detail = f": {'; '.join(reasons)}" if reasons else ""
            add_event(
                device, DeviceEvent.Kind.STATUS_CHANGE, f"{device.name} is {new_status.upper()}{detail}"[:300],
                severity=severity, data={"from": old, "to": new_status, "reasons": reasons},
            )
    broadcast(
        device.organization_id,
        "device.update",
        {
            "id": str(device.pk),
            "name": device.name,
            "status": device.status,
            "status_reasons": device.status_reasons,
            "last_seen_at": device.last_seen_at,
            "latest": device.latest,
        },
    )
    return device.status
