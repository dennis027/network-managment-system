import difflib
import hashlib
import time

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

from apps.devices.models import Device, DeviceEvent
from apps.devices.services import add_event
from apps.monitoring.collectors.base import CollectorError
from apps.monitoring.models import Collector
from apps.monitoring.tasks import _in_scope, _mark

from . import ssh
from .models import ConfigBackup

KEEP_UNCHANGED = 10  # unchanged snapshots kept per device; every changed one is kept


@shared_task(name="configs.backup_device", ignore_result=True, soft_time_limit=120, time_limit=150)
def backup_device(device_id):
    lock = f"poll-lock:config:{device_id}"
    if not cache.add(lock, 1, timeout=180):
        return "locked"
    try:
        device = Device.objects.select_related("organization", "monitoring_profile", "ssh_credential").filter(pk=device_id).first()
        if device is None or device.ssh_credential is None:
            return "gone"
        if not _in_scope(device):
            _mark(device, Collector.CONFIG, False, "Address is outside the organisation's authorised networks; not polled", count_failure=False)
            return "out-of-scope"
        cred = device.ssh_credential
        started = time.monotonic()
        try:
            command = ssh.command_for(device.vendor, device.os_version)
            pinned = cred.options.get("host_key_sha256") or device.ssh_host_key_sha256
            output, fingerprint = ssh.fetch(device.management_ip, int(cred.options.get("port", 22)), cred.secret, command, pinned)
        except ssh.HostKeyMismatch as exc:
            add_event(device, DeviceEvent.Kind.HOST_KEY_CHANGED, f"{device.name}: SSH host key changed; backup refused",
                      severity=DeviceEvent.Severity.CRITICAL, data={"expected": exc.expected, "actual": exc.actual})
            _mark(device, Collector.CONFIG, False, str(exc))
            return "host-key-mismatch"
        except CollectorError as exc:
            _mark(device, Collector.CONFIG, False, str(exc), int((time.monotonic() - started) * 1000))
            return "failed"
        if not device.ssh_host_key_sha256:
            Device.objects.filter(pk=device.pk).update(ssh_host_key_sha256=fingerprint)  # TOFU pin
        store(device, command, output)
        _mark(device, Collector.CONFIG, True, duration_ms=int((time.monotonic() - started) * 1000))
        return "ok"
    finally:
        cache.delete(lock)


def store(device, command, raw_output):
    content = ssh.normalise(raw_output)
    digest = hashlib.sha256(content.encode()).hexdigest()
    previous = ConfigBackup.objects.filter(device=device).first()
    if previous and previous.sha256 == digest:
        # Unchanged: keep the history bounded.
        unchanged = ConfigBackup.objects.filter(device=device, changed=False).values_list("pk", flat=True)[KEEP_UNCHANGED:]
        ConfigBackup.objects.filter(pk__in=list(unchanged)).delete()
        ConfigBackup.objects.filter(pk=previous.pk).update(updated_at=timezone.now())
        return previous
    diff_lines = []
    added = removed = 0
    if previous:
        diff_lines = list(difflib.unified_diff(previous.content.splitlines(), content.splitlines(), "previous", "current", lineterm="", n=2))
        added = sum(1 for l in diff_lines if l.startswith("+") and not l.startswith("+++"))
        removed = sum(1 for l in diff_lines if l.startswith("-") and not l.startswith("---"))
    backup = ConfigBackup.objects.create(
        organization_id=device.organization_id, device=device, command=command, content=content, sha256=digest,
        size=len(content), changed=previous is not None, diff="\n".join(diff_lines)[:200_000], lines_added=added, lines_removed=removed,
    )
    if previous:
        add_event(device, DeviceEvent.Kind.CONFIG_CHANGE, f"{device.name}: configuration changed (+{added} / −{removed} lines)",
                  severity=DeviceEvent.Severity.WARNING, data={"backup": backup.pk, "added": added, "removed": removed})
    return backup
