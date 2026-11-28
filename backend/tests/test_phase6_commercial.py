"""Phase 6: plans & limits, MSP hierarchy, customer portal, platform admin, SLA."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.limits import device_limit, usage
from apps.devices.models import CredentialProfile, Device, DeviceGroup, MonitoringProfile
from apps.monitoring.models import MetricRollup, RollupCursor
from apps.organizations.models import Membership, Organization, Role

from .conftest import PASSWORD, client_for, make_member, make_org

pytestmark = pytest.mark.django_db


# ---- plans -----------------------------------------------------------------------------------------
def test_plans_seeded_and_public():
    from rest_framework.test import APIClient

    codes = [p["code"] for p in APIClient().get("/api/plans/").data["results"]]
    assert codes == ["free", "pro", "enterprise", "msp"]


def test_free_plan_limits_and_feature_gates():
    org = make_org("Small WISP", max_devices=0, plan="free")
    c = client_for(make_member(org, Role.OWNER, email="o@wisp.test"), org)
    assert device_limit(org) == 25
    # feature gates
    assert c.get("/api/flows/top/").status_code == 403
    assert c.post("/api/service-checks/", {"name": "x", "kind": "tcp", "target": "10.0.0.1", "port": 22}, format="json").status_code == 403
    ssh = c.post("/api/credentials/", {"name": "s", "kind": "ssh", "secret": {"username": "u", "password": "p"}}, format="json").data["id"]
    r = c.post("/api/devices/", {"name": "r", "management_ip": "10.0.0.9", "ssh_credential": ssh}, format="json")
    assert r.status_code == 403 and "plan" in str(r.data)
    assert c.post("/api/devices/", {"name": "r", "management_ip": "10.0.0.9", "flow_enabled": True}, format="json").status_code == 403
    assert c.post("/api/monitoring-profiles/", {"name": "fast", "snmp_interval": 30}, format="json").status_code == 400  # free floor 60 s
    # device quota from plan
    prof = MonitoringProfile.objects.get(organization=org)
    Device.objects.bulk_create([Device(organization=org, name=f"d{i}", management_ip=f"10.1.0.{i}", monitoring_profile=prof) for i in range(25)])
    r = c.post("/api/devices/", {"name": "one-too-many", "management_ip": "10.2.0.1"}, format="json")
    assert r.status_code == 400 and "25" in str(r.data)
    u = c.get("/api/organizations/usage/").data
    assert u["devices"] == {"used": 25, "limit": 25} and u["plan"]["code"] == "free"


def test_user_quota():
    org = make_org("Tiny", plan="free")
    owner = make_member(org, Role.OWNER, email="own@tiny.test")
    make_member(org, Role.VIEWER, email="v1@tiny.test")
    make_member(org, Role.VIEWER, email="v2@tiny.test")
    User.objects.create_user("v3@tiny.test", PASSWORD)
    r = client_for(owner, org).post("/api/members/", {"email": "v3@tiny.test", "role": "viewer"}, format="json")
    assert r.status_code == 400 and "User limit" in str(r.data)


def test_registration_uses_default_plan():
    from rest_framework.test import APIClient

    APIClient().post("/api/auth/register/", {"email": "n@x.test", "password": PASSWORD, "organization_name": "New"}, format="json")
    org = Organization.objects.get(name="New")
    assert org.plan == "free" and org.max_devices == 0


# ---- platform admin ------------------------------------------------------------------------------------
def test_platform_admin_manages_subscriptions(org):
    staff = User.objects.create_user("ops@den.test", PASSWORD, is_staff=True)
    c = client_for(staff)
    listed = c.get("/api/platform/organizations/").data["results"]
    assert any(o["name"] == org.name for o in listed)
    assert c.patch(f"/api/platform/organizations/{org.pk}/", {"plan": "nope"}, format="json").status_code == 400
    assert c.patch(f"/api/platform/organizations/{org.pk}/", {"plan": "pro"}, format="json").data["plan"] == "pro"
    c.patch(f"/api/platform/organizations/{org.pk}/", {"subscription_status": "cancelled"}, format="json")
    org.refresh_from_db()
    assert not org.is_active
    tenant_user = make_member(make_org("Other"), Role.OWNER, email="x@o.test")
    assert client_for(tenant_user).get("/api/platform/organizations/").status_code == 403


# ---- MSP ------------------------------------------------------------------------------------------------
def test_msp_manages_customer_orgs():
    msp = make_org("Fibre MSP", plan="msp")
    admin = make_member(msp, Role.ADMIN, email="admin@msp.test")
    viewer = make_member(msp, Role.VIEWER, email="viewer@msp.test")
    c = client_for(admin, msp)
    r = c.post("/api/organizations/customers/", {"name": "Hotel Serena", "kind": "hospitality"}, format="json")
    assert r.status_code == 201 and r.data["parent"] == msp.pk
    child = Organization.objects.get(pk=r.data["id"])
    # MSP admin works inside the customer org without a direct membership
    cc = client_for(admin, child)
    assert cc.get("/api/devices/").status_code == 200
    from apps.organizations.models import AuthorisedNetwork

    AuthorisedNetwork.objects.create(organization=child, cidr="10.0.0.0/8")
    assert cc.post("/api/devices/", {"name": "hotel-gw", "management_ip": "10.4.4.1"}, format="json").status_code == 201
    names = [o["name"] for o in client_for(admin).get("/api/organizations/").data["results"]]
    assert "Hotel Serena" in names and "Fibre MSP" in names
    # MSP viewers do not inherit access
    assert client_for(viewer, child).get("/api/devices/").status_code == 403


def test_non_msp_plan_parent_gets_no_access():
    parent = make_org("Corp", plan="enterprise")
    admin = make_member(parent, Role.ADMIN, email="a@corp.test")
    child = Organization.objects.create(name="Subsidiary", parent=parent)
    assert client_for(admin, child).get("/api/devices/").status_code == 403
    assert client_for(admin, parent).post("/api/organizations/customers/", {"name": "X"}, format="json").status_code == 403


# ---- customer portal ----------------------------------------------------------------------------------
@pytest.fixture
def portal(org, owner):
    prof = MonitoringProfile.objects.get(organization=org)
    mine = Device.objects.create(organization=org, name="hotel-ap", management_ip="10.9.0.1", monitoring_profile=prof, status="up")
    other = Device.objects.create(organization=org, name="isp-core", management_ip="10.9.0.2", monitoring_profile=prof, status="down")
    g = DeviceGroup.objects.create(organization=org, name="Hotel Serena")
    mine.groups.add(g)
    User.objects.create_user("guest@hotel.test", PASSWORD)
    r = client_for(owner, org).post("/api/members/", {"email": "guest@hotel.test", "role": "viewer", "device_groups": [g.pk]}, format="json")
    assert r.status_code == 201, r.data
    return client_for(User.objects.get(email="guest@hotel.test"), org), mine, other, g


def test_customer_sees_only_their_devices(portal):
    c, mine, other, _ = portal
    assert [d["name"] for d in c.get("/api/devices/").data["results"]] == ["hotel-ap"]
    assert c.get(f"/api/devices/{other.pk}/").status_code == 404
    assert c.get(f"/api/metrics/?device={other.pk}&name=cpu.load_pct").status_code == 404
    assert c.get(f"/api/metrics/?device={mine.pk}&name=cpu.load_pct").status_code == 200
    dash = c.get("/api/dashboard/summary/").data
    assert dash["devices"]["total"] == 1 and dash["devices"]["down"] == 0
    assert [n["name"] for n in c.get("/api/topology/").data["nodes"]] == ["hotel-ap"]


def test_customer_is_read_only_and_closed_out_of_org_wide_endpoints(portal):
    c, mine, _, _ = portal
    for path in ("/api/sites/", "/api/credentials/", "/api/known-macs/", "/api/audit-logs/", "/api/members/", "/api/authorised-networks/"):
        assert c.get(path).status_code == 403, path
    assert c.patch(f"/api/devices/{mine.pk}/", {"name": "x"}, format="json").status_code == 403
    assert c.post("/api/realtime/ticket/").status_code == 403  # live feed is org-wide


def test_customer_reports_are_scoped(portal):
    c, mine, other, _ = portal
    r = c.post("/api/reports/", {"kind": "availability", "format": "csv", "period_start": (timezone.now() - timedelta(days=1)).isoformat(),
                                 "period_end": timezone.now().isoformat()}, format="json")
    assert r.status_code == 201
    from apps.reports.tasks import generate

    generate(r.data["id"])
    body = c.get(f"/api/reports/{r.data['id']}/download/").content
    assert b"hotel-ap" in body and b"isp-core" not in body


def test_restricted_members_must_be_viewers(org, owner):
    g = DeviceGroup.objects.create(organization=org, name="g")
    User.objects.create_user("c@x.test", PASSWORD)
    r = client_for(owner, org).post("/api/members/", {"email": "c@x.test", "role": "operator", "device_groups": [g.pk]}, format="json")
    assert r.status_code == 400


# ---- SLA ---------------------------------------------------------------------------------------------
def test_sla_policy_report(api, org, device):
    now = timezone.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    bucket = max(month_start, now - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
    MetricRollup.objects.create(organization=org, device=device, name="icmp.available", bucket=bucket, avg=0.99, min=0, max=1, count=100)
    RollupCursor.objects.update_or_create(key="hourly", defaults={"last_bucket": bucket})
    r = api.post("/api/sla-policies/", {"name": "Gold", "target_pct": 99.5, "devices": [str(device.pk)]}, format="json")
    assert r.status_code == 201, r.data
    rep = api.get(f"/api/sla-policies/{r.data['id']}/report/").data
    assert rep["rows"][0][0] == "core-rtr-1" and rep["rows"][0][-1] == "BREACHED"
    assert rep["summary"]["Breached"] == 1
