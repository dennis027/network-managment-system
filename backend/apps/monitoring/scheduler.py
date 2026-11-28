"""Poll scheduling.

Celery Beat calls `dispatch_due_polls` every 10 s. Each due PollState gets its `next_due` pushed forward
*before* work is enqueued (so the next tick never re-dispatches it), with ±5 % jitter to spread load.
Failing SNMP/API collectors back off exponentially; ICMP keeps its cadence because it is what decides
up/down. ICMP work is batched: one task pings up to ICMP_BATCH_SIZE devices concurrently.
"""
import random
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Collector, PollState


def next_interval(ps: PollState) -> float:
    profile = ps.device.monitoring_profile
    interval = profile.interval_for(ps.collector)
    if ps.collector != Collector.ICMP and ps.consecutive_failures:
        interval = min(interval * 2 ** min(ps.consecutive_failures, 6), max(interval, settings.POLL_MAX_BACKOFF_SECONDS))
    return interval * random.uniform(0.95, 1.05)


def _enqueue(icmp_ids, snmp_ids, routeros_ids, config_ids=()):
    from apps.configs.tasks import backup_device

    from . import tasks

    batch = settings.ICMP_BATCH_SIZE
    for i in range(0, len(icmp_ids), batch):
        tasks.poll_icmp_batch.delay(icmp_ids[i:i + batch])
    for device_id in snmp_ids:
        tasks.poll_snmp.delay(device_id)
    for device_id in routeros_ids:
        tasks.poll_routeros.delay(device_id)
    for device_id in config_ids:
        backup_device.delay(device_id)


def _dispatch(queryset, now) -> dict:
    with transaction.atomic():
        due = list(
            queryset.select_for_update(skip_locked=True, of=("self",))
            .select_related("device__monitoring_profile")
            .order_by("next_due")[: settings.POLL_DISPATCH_LIMIT]
        )
        buckets = {Collector.ICMP: [], Collector.SNMP: [], Collector.ROUTEROS: [], Collector.CONFIG: []}
        for ps in due:
            ps.next_due = now + timedelta(seconds=next_interval(ps))
            buckets[ps.collector].append(str(ps.device_id))
        PollState.objects.bulk_update(due, ["next_due"])
        transaction.on_commit(
            lambda: _enqueue(buckets[Collector.ICMP], buckets[Collector.SNMP], buckets[Collector.ROUTEROS], buckets[Collector.CONFIG])
        )
    return {k: len(v) for k, v in buckets.items()}


def dispatch_due_polls(now=None) -> dict:
    now = now or timezone.now()
    qs = PollState.objects.filter(
        enabled=True,
        next_due__lte=now,
        device__monitoring_enabled=True,
        device__organization__is_active=True,
    )
    return _dispatch(qs, now)


def dispatch_device_now(device) -> dict:
    now = timezone.now()
    return _dispatch(PollState.objects.filter(device=device, enabled=True, next_due__lte=now), now)
