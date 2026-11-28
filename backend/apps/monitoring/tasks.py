import logging
import time
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, Max, Min
from django.db.models.functions import TruncHour
from django.utils import timezone

from apps.core import netscope
from apps.devices.models import Device, DeviceEvent
from apps.devices.services import add_event

from . import ingest, scheduler
from .collectors import icmp, routeros, snmp
from .collectors.base import CollectorError
from .models import Collector, MetricRollup, MetricSample, PollState, RollupCursor

log = logging.getLogger(__name__)
QUEUES = ["icmp", "snmp", "routeros", "configs", "checks", "default", "discovery", "maintenance", "notify"]


@shared_task(name="monitoring.dispatch_due_polls", ignore_result=True)
def dispatch_due_polls():
    return scheduler.dispatch_due_polls()


# --------------------------------------------------------------------------------------------- helpers
def _in_scope(device) -> bool:
    try:
        netscope.assert_ip_in_scope(device.management_ip, device.organization.authorised_cidrs())
        return True
    except netscope.ScopeError:
        return False


def _mark(device, collector, ok: bool, error: str = "", duration_ms=None, count_failure=True):
    ps = PollState.objects.filter(device=device, collector=collector).first()
    if ps is None:
        return
    now = timezone.now()
    threshold = device.monitoring_profile.down_after_failures
    was_failing = ps.consecutive_failures >= threshold
    ps.last_started_at = now
    ps.last_duration_ms = duration_ms
    if ok:
        ps.last_success_at, ps.last_error, ps.consecutive_failures = now, "", 0
        if was_failing and collector != Collector.ICMP:
            add_event(device, DeviceEvent.Kind.POLL_RECOVERED, f"{device.name}: {collector.upper()} polling recovered")
    else:
        ps.last_error = error[:300]
        if count_failure:
            ps.consecutive_failures += 1
            if ps.consecutive_failures == threshold and collector != Collector.ICMP:
                add_event(
                    device, DeviceEvent.Kind.POLL_ERROR, f"{device.name}: {collector.upper()} polling failing: {error}"[:300],
                    severity=DeviceEvent.Severity.WARNING,
                )
    ps.save()


# --------------------------------------------------------------------------------------------- ICMP
@shared_task(name="monitoring.poll_icmp_batch", ignore_result=True, soft_time_limit=50, time_limit=60)
def poll_icmp_batch(device_ids):
    devices = list(
        Device.objects.filter(pk__in=device_ids, monitoring_enabled=True).select_related("organization", "monitoring_profile")
    )
    targets = []
    for d in devices:
        if _in_scope(d):
            targets.append(d)
        else:
            _mark(d, Collector.ICMP, False, "Address is outside the organisation's authorised networks; not polled", count_failure=False)
    started = time.monotonic()
    try:
        results = icmp.ping_many([d.management_ip for d in targets])
    except CollectorError as exc:
        # Worker-side problem (e.g. ICMP sockets not permitted). Not the devices' fault: don't mark them down.
        log.error("ICMP batch failed: %s", exc)
        for d in targets:
            _mark(d, Collector.ICMP, False, str(exc), count_failure=False)
        return
    duration = int((time.monotonic() - started) * 1000)
    for d in targets:
        result = results.get(d.management_ip)
        if result is None:
            continue
        ingest.ingest_ping(d, result)
        _mark(d, Collector.ICMP, result.alive, "" if result.alive else "No echo reply", duration)
        ingest.reevaluate_status(d)


# --------------------------------------------------------------------------------------------- SNMP / API
def _management_poll(device_id, collector, run):
    lock = f"poll-lock:{collector}:{device_id}"
    if not cache.add(lock, 1, timeout=120):
        return "locked"
    try:
        device = (
            Device.objects.select_related("organization", "monitoring_profile", "snmp_credential", "routeros_credential")
            .filter(pk=device_id, monitoring_enabled=True)
            .first()
        )
        if device is None:
            return "gone"
        credential = device.snmp_credential if collector == Collector.SNMP else device.routeros_credential
        if credential is None:
            _mark(device, collector, False, "No credential profile assigned", count_failure=False)
            return "no-credential"
        if not _in_scope(device):
            _mark(device, collector, False, "Address is outside the organisation's authorised networks; not polled", count_failure=False)
            return "out-of-scope"
        started = time.monotonic()
        try:
            reading = run(device, credential)
        except CollectorError as exc:
            _mark(device, collector, False, str(exc), int((time.monotonic() - started) * 1000))
            ingest.reevaluate_status(device)
            return "failed"
        ingest.ingest_reading(device, collector, reading)
        _mark(device, collector, True, duration_ms=int((time.monotonic() - started) * 1000))
        type(credential).objects.filter(pk=credential.pk).update(last_used_at=timezone.now())
        ingest.reevaluate_status(device)
        return "ok"
    finally:
        cache.delete(lock)


@shared_task(name="monitoring.poll_snmp", ignore_result=True, soft_time_limit=90, time_limit=110)
def poll_snmp(device_id):
    return _management_poll(
        device_id, Collector.SNMP,
        lambda d, c: snmp.poll(d.management_ip, c.kind, c.options, c.secret),
    )


@shared_task(name="monitoring.poll_routeros", ignore_result=True, soft_time_limit=90, time_limit=110)
def poll_routeros(device_id):
    return _management_poll(
        device_id, Collector.ROUTEROS,
        lambda d, c: routeros.poll(d.management_ip, c.options, c.secret),
    )


# --------------------------------------------------------------------------------------------- maintenance
@shared_task(name="monitoring.rollup_hourly", ignore_result=True, soft_time_limit=600, time_limit=660)
def rollup_hourly(max_buckets=48):
    """Aggregate closed hours into MetricRollup. Idempotent per bucket (delete + insert)."""
    now = timezone.now()
    horizon = (now - timedelta(minutes=2)).replace(minute=0, second=0, microsecond=0)  # first still-open hour
    cursor = RollupCursor.objects.filter(key="hourly").first()
    if cursor:
        bucket = cursor.last_bucket + timedelta(hours=1)
    else:
        first = MetricSample.objects.order_by("ts").values_list("ts", flat=True).first()
        if first is None:
            return 0
        bucket = first.replace(minute=0, second=0, microsecond=0)
    done = 0
    while bucket < horizon and done < max_buckets:
        end = bucket + timedelta(hours=1)
        rows = (
            MetricSample.objects.filter(ts__gte=bucket, ts__lt=end)
            .values("organization_id", "device_id", "interface_id", "name")
            .annotate(avg=Avg("value"), min=Min("value"), max=Max("value"), count=Count("id"))
        )
        with transaction.atomic():
            MetricRollup.objects.filter(bucket=bucket).delete()
            MetricRollup.objects.bulk_create(
                [MetricRollup(bucket=bucket, **row) for row in rows.iterator(chunk_size=2000)], batch_size=2000
            )
            RollupCursor.objects.update_or_create(key="hourly", defaults={"last_bucket": bucket})
        bucket = end
        done += 1
    return done


def _chunked_delete(qs, chunk=20000):
    total = 0
    while True:
        ids = list(qs.values_list("pk", flat=True)[:chunk])
        if not ids:
            return total
        total += qs.model.objects.filter(pk__in=ids).delete()[0]


@shared_task(name="monitoring.enforce_retention", ignore_result=True, soft_time_limit=1800, time_limit=1900)
def enforce_retention():
    now = timezone.now()
    raw = _chunked_delete(MetricSample.objects.filter(ts__lt=now - timedelta(days=settings.METRIC_RAW_RETENTION_DAYS)))
    rolled = _chunked_delete(MetricRollup.objects.filter(bucket__lt=now - timedelta(days=settings.METRIC_ROLLUP_RETENTION_DAYS)))
    events = _chunked_delete(DeviceEvent.objects.filter(created_at__lt=now - timedelta(days=settings.EVENT_RETENTION_DAYS)))
    log.info("retention: removed %s samples, %s rollups, %s events", raw, rolled, events)
    return {"samples": raw, "rollups": rolled, "events": events}


# --------------------------------------------------------------------------------------------- worker health
@shared_task(name="monitoring.heartbeat", ignore_result=True)
def heartbeat(queue):
    cache.set(f"worker-heartbeat:{queue}", timezone.now().isoformat(), timeout=600)


@shared_task(name="monitoring.heartbeat_all", ignore_result=True)
def heartbeat_all():
    for queue in QUEUES:
        heartbeat.apply_async((queue,), queue=queue, expires=60)
