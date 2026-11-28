import random
from datetime import timedelta

from celery import shared_task
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.devices.models import DeviceEvent
from apps.devices.services import add_event
from apps.monitoring.realtime import broadcast

from . import probes
from .models import CheckResult, ServiceCheck


@shared_task(name="checks.dispatch", ignore_result=True)
def dispatch():
    now = timezone.now()
    with transaction.atomic():
        due = list(
            ServiceCheck.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(enabled=True, organization__is_active=True)
            .filter(Q(next_due__lte=now) | Q(next_due__isnull=True))[:1000]
        )
        for c in due:
            c.next_due = now + timedelta(seconds=c.interval * random.uniform(0.95, 1.05))
        ServiceCheck.objects.bulk_update(due, ["next_due"])
        ids = [c.pk for c in due]
        transaction.on_commit(lambda: [run_check.delay(i) for i in ids])
    return len(ids)


def execute(check: ServiceCheck) -> probes.ProbeResult:
    try:
        ip = probes.resolve_in_scope(check.target, check.organization.authorised_cidrs())
    except probes.ScopeRefused as exc:
        return probes.ProbeResult(False, None, str(exc)[:200])
    if check.kind == ServiceCheck.Kind.TCP:
        return probes.tcp(ip, check.port or 80, check.timeout)
    if check.kind == ServiceCheck.Kind.HTTP:
        port = check.port or (443 if check.use_tls else 80)
        return probes.http_probe(ip, check.target, port, check.url_path, check.use_tls, check.expected_status, check.timeout)
    return probes.dns_probe(ip, check.dns_query or "example.com", check.timeout)


@shared_task(name="checks.run_check", ignore_result=True, soft_time_limit=60, time_limit=75)
def run_check(check_id):
    lock = f"check-lock:{check_id}"
    if not cache.add(lock, 1, 90):
        return "locked"
    try:
        check = ServiceCheck.objects.select_related("organization", "device").filter(pk=check_id, enabled=True).first()
        if check is None:
            return "gone"
        result = execute(check)
        now = timezone.now()
        CheckResult.objects.create(service_check=check, ts=now, ok=result.ok, latency_ms=result.latency_ms, detail=result.detail[:200])
        was_alerting = check.consecutive_failures >= check.failures_before_alert
        check.consecutive_failures = 0 if result.ok else check.consecutive_failures + 1
        check.last_checked_at, check.last_ok, check.last_latency_ms = now, result.ok, result.latency_ms
        check.last_error = "" if result.ok else result.detail[:300]
        if result.tls_days_left is not None:
            check.tls_days_left = result.tls_days_left
        check.save()
        if check.device_id:
            if not result.ok and check.consecutive_failures == check.failures_before_alert:
                add_event(check.device, DeviceEvent.Kind.CHECK_FAILED, f"Check '{check.name}' failing: {result.detail}"[:300],
                          severity=DeviceEvent.Severity.WARNING, data={"check": check.pk})
            elif result.ok and was_alerting:
                add_event(check.device, DeviceEvent.Kind.CHECK_RECOVERED, f"Check '{check.name}' recovered", data={"check": check.pk})
        broadcast(check.organization_id, "check.update", {"id": check.pk, "ok": result.ok, "latency_ms": result.latency_ms, "detail": result.detail})
        return "ok" if result.ok else "failed"
    finally:
        cache.delete(lock)


@shared_task(name="checks.enforce_retention", ignore_result=True)
def enforce_retention(days=30):
    CheckResult.objects.filter(ts__lt=timezone.now() - timedelta(days=days)).delete()
