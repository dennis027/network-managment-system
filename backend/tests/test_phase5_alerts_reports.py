"""Phase 5: alert engine, notification channels, incidents API, reports."""
import hashlib
import hmac
import json
from datetime import timedelta
from unittest import mock

import pytest
from django.core import mail
from django.utils import timezone

from apps.alerts import engine
from apps.alerts.channels import DeliveryError, send, validate
from apps.alerts.models import AlertRule, Incident, MaintenanceWindow, Notification, NotificationChannel, UserNotification
from apps.alerts.tasks import deliver
from apps.core import outbound
from apps.devices.models import Device, DeviceEvent, Interface, MonitoringProfile
from apps.devices.services import add_event
from apps.monitoring.models import MetricRollup, MetricSample, RollupCursor
from apps.network.models import Neighbor
from apps.organizations.models import Role
from apps.reports import data as report_data
from apps.reports.models import Report, ReportSchedule
from apps.reports.tasks import generate, next_run, previous_period, run_schedules

from .conftest import client_for, make_member

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _email(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@pytest.fixture
def webhook(org):
    return NotificationChannel.objects.create(organization=org, name="noc-hook", kind="webhook", min_severity="info",
                                              config={"url": "https://hooks.example.com/den"}, secret={"signing_secret": "s3cr3t"})


@pytest.fixture
def inbox(org):
    return NotificationChannel.objects.create(organization=org, name="inbox", kind="in_app", min_severity="info", config={"min_role": "operator"})


@pytest.fixture
def down_rule(org, webhook, inbox):
    r = AlertRule.objects.create(organization=org, name="Device down", trigger="device_status", statuses=["down"], severity="critical")
    r.channels.set([webhook, inbox])
    return r


def status_event(device, to, frm="up"):
    Device.objects.filter(pk=device.pk).update(status=to)
    device.refresh_from_db()
    return add_event(device, DeviceEvent.Kind.STATUS_CHANGE, f"{device.name} is {to.upper()}", severity="critical" if to == "down" else "info",
                     data={"from": frm, "to": to})


@pytest.fixture
def posted():
    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw))
        return 200, "ok"

    with mock.patch.object(outbound, "post", side_effect=fake_post):
        yield calls


def test_down_opens_incident_notifies_and_up_resolves(owner, device, down_rule, posted, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "down")
    inc = Incident.objects.get(device=device)
    assert inc.status == "open" and inc.severity == "critical" and inc.title == "core-rtr-1 is DOWN"
    assert len(posted) == 1 and posted[0][0] == "https://hooks.example.com/den"
    assert Notification.objects.filter(incident=inc, status="sent").count() == 2
    assert UserNotification.objects.filter(user=owner, incident=inc).exists()

    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "down")  # recurrence: same incident, no new page
    inc.refresh_from_db()
    assert inc.occurrences == 2 and len(posted) == 1

    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "up", "down")
    inc.refresh_from_db()
    assert inc.status == "resolved" and inc.resolved_by is None
    assert json.loads(posted[-1][1]["body"])["reason"] == "resolved"


def test_webhook_signature_is_verifiable(device, webhook, posted):
    inc = Incident(organization=device.organization, device=device, severity="warning", title="t", first_seen=timezone.now(), last_seen=timezone.now())
    send(webhook, inc, "opened")
    kw = posted[0][1]
    ts, body = kw["headers"]["X-DEN-Timestamp"], kw["body"]
    expected = hmac.new(b"s3cr3t", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    assert kw["headers"]["X-DEN-Signature"] == f"sha256={expected}"


def test_maintenance_window_suppresses(org, device, down_rule, posted, django_capture_on_commit_callbacks):
    w = MaintenanceWindow.objects.create(organization=org, name="upgrade", starts_at=timezone.now() - timedelta(minutes=5),
                                         ends_at=timezone.now() + timedelta(hours=1))
    w.devices.add(device)
    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "down")
    inc = Incident.objects.get(device=device)
    assert inc.suppressed and posted == [] and not Notification.objects.exists()


def test_maintenance_window_for_other_site_does_not_suppress(org, device, down_rule, posted, django_capture_on_commit_callbacks):
    from apps.devices.models import Site

    w = MaintenanceWindow.objects.create(organization=org, name="other", starts_at=timezone.now() - timedelta(minutes=5),
                                         ends_at=timezone.now() + timedelta(hours=1))
    w.sites.add(Site.objects.create(organization=org, name="Mombasa POP"))
    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "down")
    assert not Incident.objects.get(device=device).suppressed


def test_downstream_outage_grouped_under_root(org, device, down_rule, posted, django_capture_on_commit_callbacks):
    core = Device.objects.create(organization=org, name="core", management_ip="10.0.0.1", status="up", monitoring_profile=device.monitoring_profile)
    access = Device.objects.create(organization=org, name="access", management_ip="10.0.0.3", status="up", monitoring_profile=device.monitoring_profile)
    for a, b in ((core, device), (device, access)):
        Neighbor.objects.create(organization=org, device=a, protocol="lldp", local_interface="e", remote_name=b.name, remote_device=b, last_seen=timezone.now())
    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "down")
        status_event(access, "down")
    root = Incident.objects.get(device=device)
    child = Incident.objects.get(device=access)
    assert child.parent == root and root.parent is None
    assert len(posted) == 1  # one page for the outage, not two


def test_event_rule_and_quiet_period_auto_resolve(org, device, webhook, posted, django_capture_on_commit_callbacks):
    r = AlertRule.objects.create(organization=org, name="Reboots", trigger="event", event_kinds=["reboot"], severity="warning", auto_resolve_minutes=30)
    r.channels.add(webhook)
    with django_capture_on_commit_callbacks(execute=True):
        add_event(device, DeviceEvent.Kind.REBOOT, "core-rtr-1 restarted", severity="warning")
    inc = Incident.objects.get(rule=r)
    assert inc.status == "open" and len(posted) == 1
    engine.housekeeping(now=timezone.now() + timedelta(minutes=31))
    inc.refresh_from_db()
    assert inc.status == "resolved"


def test_link_up_resolves_link_down_incident(org, device):
    r = AlertRule.objects.create(organization=org, name="Links", trigger="event", event_kinds=["link_down"])
    iface = Interface.objects.create(organization=org, device=device, name="ether1")
    add_event(device, DeviceEvent.Kind.LINK_DOWN, "ether1 down", interface=iface)
    assert Incident.objects.get(rule=r).status == "open"
    add_event(device, DeviceEvent.Kind.LINK_UP, "ether1 up", interface=iface)
    assert Incident.objects.get(rule=r).status == "resolved"


def test_metric_rule_for_cycles_and_resolution(org, device):
    r = AlertRule.objects.create(organization=org, name="CPU", trigger="metric", metric="cpu.load_pct", operator=">=", threshold=90, for_cycles=2)
    Device.objects.filter(pk=device.pk).update(latest={"cpu.load_pct": 95}, status="up")
    assert engine.evaluate_metric_rules() == 0  # first breach only counts
    assert engine.evaluate_metric_rules() == 1
    inc = Incident.objects.get(rule=r)
    assert "cpu.load_pct 95.0 >= 90" in inc.title
    Device.objects.filter(pk=device.pk).update(latest={"cpu.load_pct": 20})
    engine.evaluate_metric_rules()
    inc.refresh_from_db()
    assert inc.status == "resolved"


def test_interface_metric_rule(org, device):
    AlertRule.objects.create(organization=org, name="Saturation", trigger="metric", metric="if.util_pct", operator=">", threshold=80)
    Device.objects.filter(pk=device.pk).update(status="up")
    Interface.objects.create(organization=org, device=device, name="wan", utilization_pct=93)
    Interface.objects.create(organization=org, device=device, name="lan", utilization_pct=12)
    engine.evaluate_metric_rules()
    assert [i.interface.name for i in Incident.objects.all()] == ["wan"]


def test_rule_scoping_by_tags_and_groups(org, device):
    from apps.devices.models import DeviceGroup

    r = AlertRule.objects.create(organization=org, name="core only", trigger="device_status", all_devices=False)
    assert not engine.rule_matches_device(r, device)
    g = DeviceGroup.objects.create(organization=org, name="core")
    device.groups.add(g)
    r.groups.add(g)
    assert engine.rule_matches_device(r, device)
    r.tags = ["pop-nbo"]
    r.save()
    assert not engine.rule_matches_device(r, device)


def test_escalation_and_repeat(org, device, webhook, inbox, posted, django_capture_on_commit_callbacks):
    r = AlertRule.objects.create(organization=org, name="Down", trigger="device_status", statuses=["down"], escalate_after_minutes=15, repeat_minutes=60)
    r.channels.add(inbox)
    r.escalation_channels.add(webhook)
    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "down")
    assert posted == []
    engine.housekeeping(now=timezone.now() + timedelta(minutes=16))
    assert len(posted) == 1 and json.loads(posted[0][1]["body"])["reason"] == "escalation"
    engine.housekeeping(now=timezone.now() + timedelta(minutes=17))
    assert len(posted) == 1  # escalates once
    inc = Incident.objects.get(rule=r)
    engine.acknowledge(inc, None)
    engine.housekeeping(now=timezone.now() + timedelta(hours=3))
    assert Notification.objects.filter(reason="repeat").count() == 0  # acknowledged incidents stop repeating


def test_min_severity_filter(org, device, webhook, posted, django_capture_on_commit_callbacks):
    webhook.min_severity = "critical"
    webhook.save()
    r = AlertRule.objects.create(organization=org, name="Warn", trigger="device_status", statuses=["warning"], severity="warning")
    r.channels.add(webhook)
    with django_capture_on_commit_callbacks(execute=True):
        status_event(device, "warning")
    assert Incident.objects.filter(rule=r).exists() and posted == []


def test_failed_delivery_is_recorded(org, device, webhook):
    inc = Incident.objects.create(organization=org, device=device, fingerprint="x", severity="critical", title="t", first_seen=timezone.now(), last_seen=timezone.now())
    n = Notification.objects.create(organization=org, incident=inc, channel=webhook, reason="opened")
    with mock.patch.object(outbound, "post", return_value=(500, "boom")):
        deliver.apply(args=(n.pk,))
    n.refresh_from_db()
    webhook.refresh_from_db()
    assert n.status == "failed" and "HTTP 500" in n.error and "HTTP 500" in webhook.last_error


# ---- outbound SSRF -----------------------------------------------------------------------------------
@pytest.mark.parametrize("url", ["http://hooks.example.com/x", "https://user:pw@hooks.example.com/", "ftp://x/"])
def test_outbound_url_rules(url):
    with pytest.raises(outbound.OutboundError):
        outbound.validate_url(url)


@pytest.mark.parametrize("addr", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.0.10"])
def test_outbound_refuses_internal_addresses(addr):
    with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", (addr, 443))]):
        with pytest.raises(outbound.OutboundError, match="non-public"):
            outbound.post("https://hooks.example.com/x", json={})


def test_outbound_allow_list(settings):
    settings.OUTBOUND_ALLOW_CIDRS = ["10.50.0.0/16"]
    with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.50.1.1", 443))]):
        assert outbound._vet("hooks.internal") == "10.50.1.1"


def test_telegram_and_sms_payloads(org, device, posted):
    inc = Incident(organization=org, device=device, severity="critical", title="core-rtr-1 is DOWN", first_seen=timezone.now(), last_seen=timezone.now())
    tg = NotificationChannel(organization=org, kind="telegram", config={"chat_id": "-100123"}, secret={"bot_token": "123:" + "A" * 35})
    send(tg, inc, "opened")
    assert posted[-1][0].startswith("https://api.telegram.org/bot123:") and posted[-1][1]["json"]["chat_id"] == "-100123"
    at = NotificationChannel(organization=org, kind="sms", config={"provider": "africastalking", "username": "den", "numbers": ["+254712345678"]},
                             secret={"api_key": "k"})
    send(at, inc, "opened")
    assert posted[-1][1]["form"]["to"] == "+254712345678" and posted[-1][1]["headers"]["apiKey"] == "k"


@pytest.mark.parametrize("kind,config,secret,field", [
    ("email", {"recipients": ["not-an-email"]}, {}, "recipients"),
    ("telegram", {"chat_id": "x y"}, {"bot_token": "nope"}, "bot_token"),
    ("webhook", {"url": "http://insecure.example.com"}, {}, "url"),
    ("sms", {"provider": "africastalking", "numbers": ["0712345678"]}, {}, "numbers"),
])
def test_channel_validation(kind, config, secret, field):
    with pytest.raises(ValueError) as exc:
        validate(kind, config, secret)
    assert field in exc.value.args[0]


def test_channel_api_secret_write_only_and_test_endpoint(api, posted):
    r = api.post("/api/notification-channels/", {"name": "tg", "kind": "telegram", "config": {"chat_id": "-100"},
                                                 "secret": {"bot_token": "123:" + "B" * 35}}, format="json")
    assert r.status_code == 201 and "BBBB" not in str(r.data) and r.data["secret_fields_set"] == ["bot_token"]
    t = api.post(f"/api/notification-channels/{r.data['id']}/test/")
    assert t.data == {"ok": True} and "TEST" in posted[-1][1]["json"]["text"]


def test_incident_api_roles(org, device, down_rule, posted):
    status_event(device, "down")
    inc = Incident.objects.get(device=device)
    viewer = client_for(make_member(org, Role.VIEWER, email="v@x.com"), org)
    operator = client_for(make_member(org, Role.OPERATOR, email="o@x.com"), org)
    assert viewer.get("/api/incidents/").data["count"] == 1
    assert viewer.post(f"/api/incidents/{inc.pk}/acknowledge/").status_code == 403
    r = operator.post(f"/api/incidents/{inc.pk}/acknowledge/", {"message": "on it"}, format="json")
    assert r.data["status"] == "acknowledged"
    operator.post(f"/api/incidents/{inc.pk}/note/", {"message": "fibre cut at km 12"}, format="json")
    detail = operator.get(f"/api/incidents/{inc.pk}/").data
    assert [a["action"] for a in detail["activity"]][:1] == ["opened"] and any(a["message"] == "fibre cut at km 12" for a in detail["activity"])
    assert operator.post(f"/api/incidents/{inc.pk}/resolve/").data["status"] == "resolved"


def test_rule_api_validation(api):
    assert api.post("/api/alert-rules/", {"name": "x", "trigger": "metric"}, format="json").status_code == 400
    assert api.post("/api/alert-rules/", {"name": "x", "trigger": "event", "event_kinds": ["nonsense"]}, format="json").status_code == 400
    assert api.post("/api/alert-rules/", {"name": "x", "trigger": "event", "event_kinds": ["new_mac", "config_change"]}, format="json").status_code == 201


def test_inbox_api(api, owner, org):
    UserNotification.objects.create(organization=org, user=owner, title="hello", severity="info")
    assert api.get("/api/inbox/unread-count/").data == {"unread": 1}
    api.post("/api/inbox/mark-read/", {}, format="json")
    assert api.get("/api/inbox/unread-count/").data == {"unread": 0}


# ---- reports -----------------------------------------------------------------------------------------
def _seed_metrics(org, device):
    now = timezone.now()
    base = (now - timedelta(hours=5)).replace(minute=0, second=0, microsecond=0)
    for h in range(3):
        MetricRollup.objects.create(organization=org, device=device, name="icmp.available", bucket=base + timedelta(hours=h),
                                    avg=1.0 if h != 1 else 0.5, min=0, max=1, count=120)
        MetricRollup.objects.create(organization=org, device=device, name="cpu.load_pct", bucket=base + timedelta(hours=h), avg=30, min=10, max=70, count=60)
    RollupCursor.objects.update_or_create(key="hourly", defaults={"last_bucket": base + timedelta(hours=2)})
    MetricSample.objects.create(organization=org, device=device, name="icmp.available", value=1, ts=base + timedelta(hours=3, minutes=5))
    return base, now


def test_availability_combines_rollups_and_raw(org, device):
    start, now = _seed_metrics(org, device)
    result = report_data.availability(org, start, now, {})
    # (120 + 60 + 120 + 1) / 361 available samples
    assert result["rows"][0][2] == f"{301 / 361 * 100:.3f}%"


@pytest.mark.parametrize("kind", ["availability", "bandwidth", "resources", "interfaces", "vpn", "incidents", "customers", "sla", "monthly"])
@pytest.mark.parametrize("fmt", ["pdf", "csv"])
def test_every_report_renders(org, device, kind, fmt):
    start, now = _seed_metrics(org, device)
    r = Report.objects.create(organization=org, kind=kind, format=fmt, period_start=start, period_end=now)
    generate(r.pk)
    r.refresh_from_db()
    assert r.status == "done", r.error
    content = bytes(r.content)
    assert content.startswith(b"%PDF") if fmt == "pdf" else b"," in content


def test_report_api_and_download(api, device):
    start = timezone.now() - timedelta(days=1)
    r = api.post("/api/reports/", {"kind": "availability", "format": "csv", "period_start": start.isoformat(), "period_end": timezone.now().isoformat()}, format="json")
    assert r.status_code == 201
    generate(r.data["id"])
    resp = api.get(f"/api/reports/{r.data['id']}/download/")
    assert resp.status_code == 200 and resp["Content-Type"].startswith("text/csv") and b"core-rtr-1" in resp.content


def test_schedules_periods_and_email(org, device):
    from datetime import datetime, timezone as tz

    now = datetime(2026, 3, 4, 10, 0, tzinfo=tz.utc)  # a Wednesday
    assert previous_period("daily", now) == (datetime(2026, 3, 3, tzinfo=tz.utc), datetime(2026, 3, 4, tzinfo=tz.utc))
    assert previous_period("weekly", now) == (datetime(2026, 2, 23, tzinfo=tz.utc), datetime(2026, 3, 2, tzinfo=tz.utc))
    assert previous_period("monthly", now) == (datetime(2026, 2, 1, tzinfo=tz.utc), datetime(2026, 3, 1, tzinfo=tz.utc))
    assert next_run("monthly", now) == datetime(2026, 4, 1, 1, tzinfo=tz.utc)
    s = ReportSchedule.objects.create(organization=org, name="weekly avail", kind="availability", format="pdf", frequency="weekly",
                                      recipients=["noc@example.com"], next_run_at=timezone.now() - timedelta(minutes=1))
    run_schedules()
    s.refresh_from_db()
    assert s.last_run_at and s.next_run_at > timezone.now()
    assert len(mail.outbox) == 1 and mail.outbox[0].attachments[0][0].endswith(".pdf")
