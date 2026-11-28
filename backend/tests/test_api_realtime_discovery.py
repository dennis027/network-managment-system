import asyncio
from datetime import timedelta
from unittest import mock

import pytest
from channels.testing import WebsocketCommunicator
from django.utils import timezone

from apps.devices.models import Device, Interface
from apps.discovery import tasks as discovery_tasks
from apps.discovery.models import DiscoveredHost, DiscoveryJob
from apps.monitoring.collectors.base import PingResult
from apps.monitoring.models import MetricRollup, MetricSample
from apps.monitoring.realtime import broadcast
from config.asgi import application

from .conftest import client_for


# ---- metrics & dashboard -----------------------------------------------------------------------------
@pytest.mark.django_db
def test_metrics_endpoint_raw_and_rollup(api, device):
    now = timezone.now()
    for i in range(5):
        MetricSample.objects.create(organization=device.organization, device=device, name="cpu.load_pct", value=i, ts=now - timedelta(minutes=i))
    r = api.get(f"/api/metrics/?device={device.pk}&name=cpu.load_pct,mem.used_pct")
    assert r.status_code == 200 and r.data["resolution"] == "raw"
    cpu, mem = r.data["series"]
    assert len(cpu["points"]) == 5 and mem["points"] == []
    MetricRollup.objects.create(organization=device.organization, device=device, name="cpu.load_pct", bucket=now - timedelta(days=5), avg=2, min=0, max=4, count=5)
    r = api.get(f"/api/metrics/?device={device.pk}&name=cpu.load_pct&from={(now - timedelta(days=7)).isoformat()}".replace("+", "%2B"))
    assert r.data["resolution"] == "hour" and r.data["series"][0]["points"][0][1:] == [2, 0, 4]
    assert api.get(f"/api/metrics/?device={device.pk}").status_code == 400
    assert api.get(f"/api/metrics/?device={device.pk}&name=x&from=garbage").status_code == 400


@pytest.mark.django_db
def test_dashboard_summary(api, org, device):
    device.status = "up"
    device.latest = {"icmp.rtt_avg_ms": 10, "icmp.loss_pct": 0, "ppp.pppoe_sessions": 40, "ppp.active_sessions": 41, "ppp.l2tp_sessions": 1, "cpu.load_pct": 30}
    device.save()
    Device.objects.create(organization=org, name="down-1", management_ip="10.0.0.2", monitoring_profile=device.monitoring_profile, status="down")
    Interface.objects.create(organization=org, device=device, name="wan", in_bps=8e6, out_bps=2e6, is_uplink=True)
    data = api.get("/api/dashboard/summary/").data
    assert data["devices"]["total"] == 2 and data["devices"]["up"] == 1 and data["devices"]["down"] == 1
    assert data["network"]["uplink_in_bps"] == 8e6 and data["network"]["avg_latency_ms"] == 10
    assert data["sessions"]["pppoe_active"] == 40 and data["sessions"]["vpn_active"] == 1
    assert data["top_interfaces"][0]["name"] == "wan"


@pytest.mark.django_db
def test_health_and_openapi(api):
    from rest_framework.test import APIClient

    assert APIClient().get("/api/health/").data["status"] == "ok"
    schema = api.get("/api/schema/")
    assert schema.status_code == 200


# ---- realtime ----------------------------------------------------------------------------------------
@pytest.mark.django_db(transaction=True)
def test_websocket_ticket_flow_and_tenant_isolation(org, owner, other_org, other_owner):
    ticket = client_for(owner, org).post("/api/realtime/ticket/").data["ticket"]
    rival_ticket = client_for(other_owner, other_org).post("/api/realtime/ticket/").data["ticket"]

    async def scenario():
        mine = WebsocketCommunicator(application, f"/ws/live/?ticket={ticket}", headers=[(b"host", b"localhost"), (b"origin", b"http://localhost")])
        ok, _ = await mine.connect()
        assert ok
        assert (await mine.receive_json_from())["event"] == "hello"
        rival = WebsocketCommunicator(application, f"/ws/live/?ticket={rival_ticket}", headers=[(b"host", b"localhost"), (b"origin", b"http://localhost")])
        assert (await rival.connect())[0]
        await rival.receive_json_from()

        from asgiref.sync import sync_to_async

        await sync_to_async(broadcast)(org.pk, "device.update", {"id": "x", "status": "down"})
        msg = await mine.receive_json_from()
        assert msg == {"event": "device.update", "data": {"id": "x", "status": "down"}}
        assert await rival.receive_nothing(timeout=0.3)

        replay = WebsocketCommunicator(application, f"/ws/live/?ticket={ticket}", headers=[(b"host", b"localhost"), (b"origin", b"http://localhost")])
        connected, code = await replay.connect()
        assert not connected  # tickets are single use
        bogus = WebsocketCommunicator(application, "/ws/live/?ticket=nope", headers=[(b"host", b"localhost"), (b"origin", b"http://localhost")])
        assert not (await bogus.connect())[0]
        await mine.disconnect()
        await rival.disconnect()

    asyncio.run(scenario())


# ---- discovery ---------------------------------------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.parametrize(
    "cidr,ok",
    [("10.5.5.0/24", True), ("10.0.0.0/16", False), ("192.168.1.0/24", False), ("127.0.0.0/30", False)],
)
def test_discovery_scope_and_size(api, cidr, ok):
    with mock.patch.object(discovery_tasks.run_job, "delay"):
        r = api.post("/api/discovery/jobs/", {"cidr": cidr}, format="json")
    assert (r.status_code == 201) == ok, r.data


@pytest.mark.django_db
def test_only_one_running_discovery_per_org(api):
    with mock.patch.object(discovery_tasks.run_job, "delay"):
        assert api.post("/api/discovery/jobs/", {"cidr": "10.5.5.0/28"}, format="json").status_code == 201
        assert api.post("/api/discovery/jobs/", {"cidr": "10.5.6.0/28"}, format="json").status_code == 400


@pytest.mark.django_db
def test_discovery_run_and_adopt(api, org, snmp_cred):
    job = DiscoveryJob.objects.create(organization=org, cidr="10.7.7.0/29", snmp_credential=snmp_cred)

    def fake_ping(addresses, **kw):
        return {a: PingResult(a, a.endswith(".2") or a.endswith(".3"), 2, 2, 0.0, 1, 1.5, 2, 0.1) for a in addresses}

    async def fake_snmp(addresses, credential):
        return {"10.7.7.2": {"1.3.6.1.2.1.1.1.0": b"RouterOS RB5009UG+S+", "1.3.6.1.2.1.1.2.0": "1.3.6.1.4.1.14988.1", "1.3.6.1.2.1.1.5.0": b"branch-rtr"}}

    with mock.patch("apps.monitoring.collectors.icmp.ping_many", side_effect=fake_ping), mock.patch.object(discovery_tasks, "_snmp_probe_all", side_effect=fake_snmp):
        discovery_tasks.run_job(job.pk)
    job.refresh_from_db()
    assert job.status == "completed" and job.hosts_total == 6 and job.hosts_alive == 2 and job.hosts_snmp == 1
    host = DiscoveredHost.objects.get(job=job, ip_address="10.7.7.2")
    assert host.vendor == "mikrotik" and host.model == "RB5009UG+S+" and host.sys_name == "branch-rtr"

    r = api.post(f"/api/discovery/hosts/{host.pk}/adopt/", {}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["name"] == "branch-rtr" and r.data["vendor"] == "mikrotik" and r.data["snmp_credential"] == snmp_cred.pk
    assert api.post(f"/api/discovery/hosts/{host.pk}/adopt/", {}, format="json").status_code == 409


@pytest.mark.django_db
def test_discovery_rechecks_scope_at_run_time(org):
    from apps.organizations.models import AuthorisedNetwork

    job = DiscoveryJob.objects.create(organization=org, cidr="10.8.8.0/30")
    AuthorisedNetwork.objects.filter(organization=org).delete()
    with mock.patch("apps.monitoring.collectors.icmp.ping_many") as pm:
        discovery_tasks.run_job(job.pk)
    pm.assert_not_called()
    job.refresh_from_db()
    assert job.status == "failed" and "authorised" in job.error
