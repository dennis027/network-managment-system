"""seed_demo: sample data lands in its own organisation, is never polled, and survives the rollup job."""
import pytest
from django.core.management import CommandError, call_command

from apps.alerts.models import Incident
from apps.devices.models import Device
from apps.monitoring.models import MetricRollup, MetricSample, PollState
from apps.monitoring.tasks import rollup_hourly
from apps.organizations.models import Organization

from .conftest import make_member, make_org


@pytest.mark.django_db
def test_seed_demo_creates_isolated_unpolled_org():
    real_org = make_org("Real ISP")
    owner = make_member(real_org)
    call_command("seed_demo", email=owner.email)

    demo = Organization.objects.get(name="Demo ISP (sample data)")
    assert demo.memberships.filter(user=owner, role="owner").exists()
    devices = Device.objects.filter(organization=demo)
    assert devices.count() == 12 and all(d.tags == ["demo"] for d in devices)
    assert set(devices.values_list("status", flat=True)) == {"up", "warning", "down"}
    assert not PollState.objects.filter(device__organization=demo).exists()  # pollers never touch it
    assert not Device.objects.filter(organization=real_org).exists()  # the user's own org is untouched
    assert Incident.objects.filter(organization=demo, status="open").count() == 1
    assert MetricSample.objects.filter(organization=demo).exists()

    rollups_before = MetricRollup.objects.filter(organization=demo).count()
    rollup_hourly(max_buckets=1000)  # rebuilds buckets from raw samples: seeded history must survive
    assert MetricRollup.objects.filter(organization=demo).count() == rollups_before

    with pytest.raises(CommandError):
        call_command("seed_demo", email=owner.email)
    call_command("seed_demo", email=owner.email, reset=True)
    assert Organization.objects.filter(name="Demo ISP (sample data)").count() == 1
    assert Device.objects.filter(organization__name="Demo ISP (sample data)").count() == 12


@pytest.mark.django_db
def test_seed_demo_requires_existing_user():
    with pytest.raises(CommandError):
        call_command("seed_demo", email="nobody@example.com")


@pytest.mark.django_db
def test_seed_demo_needs_no_encryption_key(settings):
    """Runs from a laptop against the hosted DB: must not read or write anything encrypted."""
    from django.db import connection

    org = make_org("Keyed ISP")
    owner = make_member(org)
    owner.mfa_secret = {"totp": "x"}
    owner.save()
    settings.FIELD_ENCRYPTION_KEYS = ["U2VlZERlbW9EaWZmZXJlbnRLZXlGb3JUZXN0aW5nMDA="]  # not the key that wrote it
    call_command("seed_demo", email=owner.email)
    with connection.cursor() as cur:
        cur.execute("SELECT secret FROM alerts_notificationchannel WHERE name = 'Dashboard (in-app)'")
        assert cur.fetchone()[0] == ""
