"""Authorised network discovery: ICMP sweep, then SNMP fingerprint of responding hosts."""
import asyncio
import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.core import netscope
from apps.devices.models import Device
from apps.monitoring.collectors import fingerprint, icmp, snmp
from apps.monitoring.collectors.base import CollectorError

from .models import DiscoveredHost, DiscoveryJob

log = logging.getLogger(__name__)
SNMP_PROBE_CONCURRENCY = 16


async def _snmp_probe_all(addresses, credential):
    sem = asyncio.Semaphore(SNMP_PROBE_CONCURRENCY)

    async def probe(ip):
        async with sem:
            client = snmp.SnmpClient(ip, credential.kind, credential.options, credential.secret, timeout=1.5, retries=0)
            try:
                return ip, await client.get(snmp.SYS_DESCR, snmp.SYS_OBJECT_ID, snmp.SYS_NAME)
            except CollectorError:
                return ip, None
            finally:
                client.close()

    return dict(await asyncio.gather(*(probe(ip) for ip in addresses)))


@shared_task(name="discovery.run_job", ignore_result=True, soft_time_limit=900, time_limit=960)
def run_job(job_id):
    job = DiscoveryJob.objects.select_related("organization", "snmp_credential").filter(pk=job_id).first()
    if job is None or job.status != DiscoveryJob.Status.QUEUED:
        return
    job.status, job.started_at = DiscoveryJob.Status.RUNNING, timezone.now()
    job.save(update_fields=["status", "started_at"])
    try:
        # Re-check authorisation at execution time: the range may have been revoked since queuing.
        net = netscope.assert_network_in_scope(
            job.cidr,
            list(job.organization.authorised_networks.filter(allow_discovery=True).values_list("cidr", flat=True)),
            settings.DISCOVERY_MAX_HOSTS,
        )
        addresses = [a for a in netscope.hosts(net) if not netscope.is_denied_ip(netscope.parse_ip(a))]
        job.hosts_total = len(addresses)
        results = icmp.ping_many(addresses, count=2, timeout=1.0, concurrency=64)
        alive = [ip for ip, r in results.items() if r.alive]
        snmp_results = {}
        if job.snmp_credential and alive:
            snmp_results = asyncio.run(_snmp_probe_all(alive, job.snmp_credential))
        known = dict(Device.objects.filter(organization=job.organization, management_ip__in=alive).values_list("management_ip", "pk"))
        rows = []
        for ip in alive:
            data = snmp_results.get(ip) or {}
            descr = snmp.text(data.get(snmp.SYS_DESCR))
            oid = snmp.text(data.get(snmp.SYS_OBJECT_ID))
            facts = fingerprint.identify(oid, descr) if data else {}
            rows.append(
                DiscoveredHost(
                    organization=job.organization, job=job, ip_address=ip, alive=True,
                    rtt_ms=results[ip].rtt_avg_ms, snmp_responded=bool(data),
                    sys_name=snmp.text(data.get(snmp.SYS_NAME))[:255], sys_description=descr, sys_object_id=oid[:128],
                    vendor=facts.get("vendor", ""), model=facts.get("model", "")[:120], device_id=known.get(ip),
                )
            )
        DiscoveredHost.objects.bulk_create(rows)
        job.hosts_alive, job.hosts_snmp = len(alive), sum(1 for r in rows if r.snmp_responded)
        job.status = DiscoveryJob.Status.COMPLETED
    except (netscope.ScopeError, CollectorError) as exc:
        job.status, job.error = DiscoveryJob.Status.FAILED, str(exc)[:300]
    except Exception as exc:  # unexpected: record and re-raise for the worker log
        job.status, job.error = DiscoveryJob.Status.FAILED, f"Internal error: {exc.__class__.__name__}"
        job.finished_at = timezone.now()
        job.save()
        raise
    job.finished_at = timezone.now()
    job.save()
