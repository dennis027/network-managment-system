"""Ingestion, scheduling and worker tasks — the monitoring workflow end to end."""
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.devices.models import CredentialProfile, Device, DeviceEvent, Interface
from apps.devices.services import sync_poll_states
from apps.monitoring import ingest, scheduler, tasks
from apps.monitoring.collectors.base import CollectorError, DeviceReading, InterfaceReading, PingResult
from apps.monitoring.models import MetricSample, PollState
from apps.organizations.models import AuthorisedNetwork

pytestmark = pytest.mark.django_db


def reading(in_octets, out_octets, oper_up=True, uptime=1000, version="RouterOS 7.16", cpu=20.0, bits=64):
    return DeviceReading(
        facts={"vendor": "mikrotik", "model": "CCR", "os_version": version, "serial_number": "SN1"},
        uptime_seconds=uptime,
        metrics={"cpu.load_pct": cpu, "mem.used_pct": 40.0},
        interfaces=[
            InterfaceReading(name="ether1", if_index=1, speed_bps=1_000_000_000, admin_up=True, oper_up=oper_up,
                             in_octets=in_octets, out_octets=out_octets, counter_bits=bits, in_errors=5, out_errors=0)
        ],
    )


def ping(alive=True, loss=0.0, rtt=4.2):
    return PingResult("10.1.1.1", alive, 3, 3 if alive else 0, 100.0 if not alive else loss,
                      rtt if alive else None, rtt if alive else None, rtt if alive else None, 0.3 if alive else None)


# ---- ingestion ---------------------------------------------------------------------------------------
def test_rates_computed_from_two_polls(device):
    sync_poll_states(device)
    t0 = timezone.now()
    ingest.ingest_reading(device, "snmp", reading(1_000_000, 2_000_000), now=t0)
    assert not MetricSample.objects.filter(name="if.in_bps").exists()  # first poll = baseline only
    ingest.ingest_reading(device, "snmp", reading(1_000_000 + 12_500_000, 2_000_000 + 25_000_000), now=t0 + timedelta(seconds=10))
    iface = Interface.objects.get(device=device, name="ether1")
    assert iface.in_bps == pytest.approx(10_000_000) and iface.out_bps == pytest.approx(20_000_000)
    assert iface.utilization_pct == pytest.approx(2.0)
    names = set(MetricSample.objects.filter(device=device).values_list("name", flat=True))
    assert {"cpu.load_pct", "mem.used_pct", "if.in_bps", "if.out_bps", "if.util_pct", "if.in_errors"} <= names
    device.refresh_from_db()
    assert device.vendor == "mikrotik" and device.model == "CCR" and device.latest["cpu.load_pct"] == 20.0
    assert device.last_seen_at is not None


def test_counter_reset_produces_no_bogus_spike(device):
    sync_poll_states(device)
    t0 = timezone.now()
    ingest.ingest_reading(device, "snmp", reading(10**12, 10**12), now=t0)
    ingest.ingest_reading(device, "snmp", reading(5000, 5000, uptime=20), now=t0 + timedelta(seconds=60))
    assert Interface.objects.get(device=device).in_bps is None
    assert not MetricSample.objects.filter(name="if.in_bps").exists()


def test_reboot_link_and_version_events(device):
    sync_poll_states(device)
    t0 = timezone.now()
    ingest.ingest_reading(device, "routeros", reading(0, 0, uptime=90_000), now=t0)
    ingest.ingest_reading(device, "routeros", reading(10, 10, oper_up=False, uptime=30, version="RouterOS 7.17"), now=t0 + timedelta(minutes=1))
    kinds = list(DeviceEvent.objects.filter(device=device).values_list("kind", flat=True))
    assert "reboot" in kinds and "link_down" in kinds and "version_change" in kinds
    device.refresh_from_db()
    assert device.os_version == "RouterOS 7.17"
    assert abs((device.last_boot_at - (t0 + timedelta(minutes=1) - timedelta(seconds=30))).total_seconds()) < 1


def test_snmp_timeticks_wrap_is_not_a_reboot(device):
    t0 = timezone.now()
    near_wrap = 2**32 // 100 - 100
    ingest.ingest_reading(device, "snmp", reading(0, 0, uptime=near_wrap), now=t0)
    ingest.ingest_reading(device, "snmp", reading(0, 0, uptime=200), now=t0 + timedelta(minutes=5))
    assert not DeviceEvent.objects.filter(device=device, kind="reboot").exists()


def test_routeros_owns_traffic_when_both_collectors_enabled(org, device):
    ros = CredentialProfile.objects.create(organization=org, name="r", kind="routeros", options={"transport": "plain", "port": 8728}, secret={"username": "u", "password": "p"})
    snmpc = CredentialProfile.objects.create(organization=org, name="s", kind="snmp_v2c", secret={"community": "c"})
    device.routeros_credential, device.snmp_credential = ros, snmpc
    device.save()
    sync_poll_states(device)
    t0 = timezone.now()
    for i, src in enumerate(["snmp", "routeros", "snmp", "routeros"]):
        ingest.ingest_reading(device, src, reading(i * 10**7, i * 10**7), now=t0 + timedelta(seconds=10 * i))
    iface = Interface.objects.get(device=device)
    assert set(iface.counter_state) == {"routeros"}
    assert MetricSample.objects.filter(name="if.in_bps").count() == 1


def test_icmp_ingest_and_status_transitions_with_events(device):
    sync_poll_states(device)
    ingest.ingest_ping(device, ping())
    tasks._mark(device, "icmp", True)
    assert ingest.reevaluate_status(device) == "up"
    for _ in range(3):
        ingest.ingest_ping(device, ping(alive=False))
        tasks._mark(device, "icmp", False, "No echo reply")
        ingest.reevaluate_status(device)
    device.refresh_from_db()
    assert device.status == "down"
    events = list(DeviceEvent.objects.filter(device=device, kind="status_change").order_by("created_at").values_list("severity", flat=True))
    assert events == ["info", "warning", "critical"]  # up → degraded (missed round) → down
    assert MetricSample.objects.filter(device=device, name="icmp.available", value=0).count() == 3


def test_threshold_warning(device):
    sync_poll_states(device)
    tasks._mark(device, "icmp", True)
    ingest.ingest_ping(device, ping(loss=33.3))
    assert ingest.reevaluate_status(device) == "warning"
    device.refresh_from_db()
    assert "Packet loss" in device.status_reasons[0]


# ---- scheduler ---------------------------------------------------------------------------------------
def test_dispatch_moves_next_due_and_enqueues_once(device, snmp_cred, django_capture_on_commit_callbacks):
    device.snmp_credential = snmp_cred
    device.save()
    sync_poll_states(device)
    PollState.objects.update(next_due=timezone.now() - timedelta(seconds=1))
    with mock.patch.object(tasks.poll_icmp_batch, "delay") as icmp_delay, mock.patch.object(tasks.poll_snmp, "delay") as snmp_delay:
        with django_capture_on_commit_callbacks(execute=True):
            counts = scheduler.dispatch_due_polls()
        with django_capture_on_commit_callbacks(execute=True):
            again = scheduler.dispatch_due_polls()
    assert counts == {"icmp": 1, "snmp": 1, "routeros": 0, "config": 0} and again == {"icmp": 0, "snmp": 0, "routeros": 0, "config": 0}
    icmp_delay.assert_called_once_with([str(device.pk)])
    snmp_delay.assert_called_once_with(str(device.pk))
    ps = PollState.objects.get(device=device, collector="snmp")
    assert 55 <= (ps.next_due - timezone.now()).total_seconds() <= 65


def test_failing_management_collector_backs_off_but_icmp_does_not(device, snmp_cred):
    device.snmp_credential = snmp_cred
    device.save()
    sync_poll_states(device)
    for ps in PollState.objects.filter(device=device).select_related("device__monitoring_profile"):
        ps.consecutive_failures = 3
        base = device.monitoring_profile.interval_for(ps.collector)
        nxt = scheduler.next_interval(ps)
        if ps.collector == "icmp":
            assert nxt == pytest.approx(base, rel=0.06)
        else:
            assert nxt == pytest.approx(base * 8, rel=0.06)
        ps.consecutive_failures = 30
        assert scheduler.next_interval(ps) <= 600 * 1.05


def test_paused_devices_and_inactive_orgs_are_not_dispatched(device, org):
    sync_poll_states(device)
    PollState.objects.update(next_due=timezone.now() - timedelta(seconds=1))
    org.is_active = False
    org.save()
    assert scheduler.dispatch_due_polls() == {"icmp": 0, "snmp": 0, "routeros": 0, "config": 0}


# ---- tasks -------------------------------------------------------------------------------------------
@pytest.fixture
def lab_device(org, loopback_allowed, ros_server):
    AuthorisedNetwork.objects.create(organization=org, cidr="127.0.0.0/8")
    cred = CredentialProfile.objects.create(
        organization=org, name="lab-ros", kind="routeros",
        options={"transport": "plain", "port": ros_server.server_address[1]}, secret={"username": "nms", "password": "s3cret-pass"},
    )
    d = Device.objects.create(organization=org, name="lab-ccr", management_ip="127.0.0.1",
                              monitoring_profile=org_profile(org), routeros_credential=cred)
    sync_poll_states(d)
    return d


def org_profile(org):
    from apps.devices.models import MonitoringProfile

    return MonitoringProfile.objects.get(organization=org)


def test_poll_routeros_task_end_to_end(lab_device, ros_server):
    assert tasks.poll_routeros(str(lab_device.pk)) == "ok"
    lab_device.refresh_from_db()
    assert lab_device.vendor == "mikrotik" and lab_device.os_version.startswith("RouterOS 7")
    assert lab_device.latest["ppp.pppoe_sessions"] >= 40
    assert Interface.objects.filter(device=lab_device).exclude(if_type="simple-queue").count() == 4
    ps = PollState.objects.get(device=lab_device, collector="routeros")
    assert ps.consecutive_failures == 0 and ps.last_success_at and ps.last_duration_ms is not None
    assert lab_device.routeros_credential.__class__.objects.get(pk=lab_device.routeros_credential_id).last_used_at


def test_poll_task_refuses_out_of_scope_device(lab_device, ros_server, org):
    AuthorisedNetwork.objects.filter(organization=org, cidr="127.0.0.0/8").delete()  # authorisation revoked
    assert tasks.poll_routeros(str(lab_device.pk)) == "out-of-scope"
    assert ros_server.commands == []  # not a single packet of API traffic
    ps = PollState.objects.get(device=lab_device, collector="routeros")
    assert "authorised" in ps.last_error and ps.consecutive_failures == 0


def test_poll_task_lock_prevents_overlap(lab_device):
    from django.core.cache import cache

    cache.add(f"poll-lock:routeros:{lab_device.pk}", 1, 60)
    assert tasks.poll_routeros(str(lab_device.pk)) == "locked"


def test_poll_task_failure_counts_and_raises_event_at_threshold(lab_device):
    with mock.patch("apps.monitoring.collectors.routeros.poll", side_effect=CollectorError("Connection timed out")):
        for _ in range(3):
            assert tasks.poll_routeros(str(lab_device.pk)) == "failed"
    ps = PollState.objects.get(device=lab_device, collector="routeros")
    assert ps.consecutive_failures == 3 and ps.last_error == "Connection timed out"
    assert DeviceEvent.objects.filter(device=lab_device, kind="poll_error").count() == 1
    assert tasks.poll_routeros(str(lab_device.pk)) == "ok"
    assert DeviceEvent.objects.filter(device=lab_device, kind="poll_recovered").count() == 1


def test_icmp_batch_task(device, loopback_allowed):
    sync_poll_states(device)
    with mock.patch("apps.monitoring.collectors.icmp.ping_many", return_value={"10.1.1.1": ping()}):
        tasks.poll_icmp_batch([str(device.pk)])
    device.refresh_from_db()
    assert device.status == "up" and device.latest["icmp.rtt_avg_ms"] == 4.2


def test_worker_icmp_failure_does_not_mark_devices_down(device):
    sync_poll_states(device)
    with mock.patch("apps.monitoring.collectors.icmp.ping_many", side_effect=CollectorError("ICMP unavailable on this worker")):
        for _ in range(5):
            tasks.poll_icmp_batch([str(device.pk)])
    device.refresh_from_db()
    assert device.status != "down"
    assert PollState.objects.get(device=device, collector="icmp").consecutive_failures == 0


def test_real_icmp_to_loopback(device, loopback_allowed, org):
    """Real unprivileged ICMP echo (no mocks). Skips where the kernel forbids ping sockets."""
    from apps.monitoring.collectors import icmp

    try:
        result = icmp.ping_many(["127.0.0.1"], count=2)["127.0.0.1"]
    except CollectorError as exc:
        pytest.skip(str(exc))
    assert result.alive and result.loss_pct == 0 and result.rtt_avg_ms is not None


# ---- maintenance -------------------------------------------------------------------------------------
def test_hourly_rollup_and_retention(device, settings):
    from apps.monitoring.models import MetricRollup

    base = (timezone.now() - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
    for i, v in enumerate([10, 20, 30]):
        MetricSample.objects.create(organization=device.organization, device=device, name="cpu.load_pct", value=v, ts=base + timedelta(minutes=10 * i))
    MetricSample.objects.create(organization=device.organization, device=device, name="cpu.load_pct", value=90, ts=base + timedelta(hours=1, minutes=5))
    assert tasks.rollup_hourly() >= 2
    first = MetricRollup.objects.get(device=device, name="cpu.load_pct", bucket=base)
    assert (first.avg, first.min, first.max, first.count) == (20, 10, 30, 3)
    assert tasks.rollup_hourly() == 0 or MetricRollup.objects.filter(bucket=base).count() == 1  # idempotent

    settings.METRIC_RAW_RETENTION_DAYS = 0
    out = tasks.enforce_retention()
    assert out["samples"] == 4 and MetricSample.objects.count() == 0
    assert MetricRollup.objects.filter(device=device).exists()  # rollups outlive raw data


def test_heartbeats_feed_worker_health(api):
    tasks.heartbeat("snmp")
    data = api.get("/api/health/workers/").data
    assert data["snmp"]["status"] == "ok" and data["icmp"]["status"] == "stale"


def test_ping_ingest_with_stale_device_does_not_clobber_snmp_metrics(device):
    """Regression: ICMP batch holds a Device loaded before an SNMP poll finished in another worker."""
    stale = Device.objects.get(pk=device.pk)
    ingest.ingest_reading(device, "snmp", reading(0, 0, cpu=55.0))
    ingest.ingest_ping(stale, ping())
    latest = Device.objects.get(pk=device.pk).latest
    assert latest["cpu.load_pct"] == 55.0 and latest["icmp.rtt_avg_ms"] == 4.2


def test_metric_ingest_never_overwrites_status(device):
    stale = Device.objects.get(pk=device.pk)
    Device.objects.filter(pk=device.pk).update(status="down")
    ingest.ingest_reading(stale, "snmp", reading(0, 0))
    assert Device.objects.get(pk=device.pk).status == "down"
