import pytest

from apps.audit.models import AuditLog
from apps.devices.models import CredentialProfile, Device
from apps.organizations.models import Membership, Role

from .conftest import client_for, make_member, make_org

pytestmark = pytest.mark.django_db


def test_other_tenant_cannot_list_read_update_or_delete_devices(api, device, other_org, other_owner):
    rival = client_for(other_owner, other_org)
    assert rival.get("/api/devices/").data["count"] == 0
    assert rival.get(f"/api/devices/{device.pk}/").status_code == 404
    assert rival.patch(f"/api/devices/{device.pk}/", {"name": "pwned"}, format="json").status_code == 404
    assert rival.delete(f"/api/devices/{device.pk}/").status_code == 404
    assert rival.post(f"/api/devices/{device.pk}/poll-now/").status_code == 404
    assert rival.get(f"/api/metrics/?device={device.pk}&name=cpu.load_pct").status_code == 404
    assert rival.get(f"/api/events/?device={device.pk}").data["count"] == 0
    device.refresh_from_db()
    assert device.name == "core-rtr-1"


def test_selecting_an_org_you_dont_belong_to_is_forbidden(owner, org, other_org):
    c = client_for(owner, other_org)
    assert c.get("/api/devices/").status_code == 403
    c2 = client_for(owner)
    c2.credentials(HTTP_X_ORGANIZATION_ID="not-a-uuid")
    assert c2.get("/api/devices/").status_code == 403


def test_org_header_optional_with_single_membership_required_with_many(owner, org, other_org):
    assert client_for(owner).get("/api/devices/").status_code == 200
    Membership.objects.create(organization=other_org, user=owner, role=Role.VIEWER)
    assert client_for(owner).get("/api/devices/").status_code == 400
    assert client_for(owner, other_org).get("/api/devices/").status_code == 200


def test_cannot_attach_another_tenants_credential_or_profile(api, org, other_org):
    foreign = CredentialProfile.objects.create(organization=other_org, name="theirs", kind="snmp_v2c", secret={"community": "x"})
    r = api.post("/api/devices/", {"name": "r1", "management_ip": "10.0.0.5", "snmp_credential": foreign.pk}, format="json")
    assert r.status_code == 400 and "snmp_credential" in r.data
    from apps.devices.models import MonitoringProfile

    foreign_profile = MonitoringProfile.objects.get(organization=other_org)
    r = api.post("/api/devices/", {"name": "r1", "management_ip": "10.0.0.5", "monitoring_profile": foreign_profile.pk}, format="json")
    assert r.status_code == 400 and "monitoring_profile" in r.data


@pytest.mark.parametrize(
    "role,can_read,can_create,can_poll,can_read_creds,can_read_audit",
    [
        (Role.VIEWER, True, False, False, False, False),
        (Role.OPERATOR, True, False, True, False, False),
        (Role.ADMIN, True, True, True, True, True),
        (Role.OWNER, True, True, True, True, True),
    ],
)
def test_role_matrix(org, device, role, can_read, can_create, can_poll, can_read_creds, can_read_audit):
    user = make_member(org, role, email=f"{role}@example.com")
    c = client_for(user, org)
    assert (c.get("/api/devices/").status_code == 200) == can_read
    created = c.post("/api/devices/", {"name": f"n-{role}", "management_ip": f"10.9.9.{len(role)}"}, format="json")
    assert (created.status_code == 201) == can_create, created.data
    assert (c.post(f"/api/devices/{device.pk}/poll-now/").status_code == 202) == can_poll
    assert (c.get("/api/credentials/").status_code == 200) == can_read_creds
    assert (c.get("/api/audit-logs/").status_code == 200) == can_read_audit


def test_only_owner_can_authorise_networks_and_attestation_required(org, owner):
    admin = make_member(org, Role.ADMIN, email="admin@example.com")
    assert client_for(admin, org).post("/api/authorised-networks/", {"cidr": "192.168.0.0/16", "attestation": True}, format="json").status_code == 403
    c = client_for(owner, org)
    r = c.post("/api/authorised-networks/", {"cidr": "192.168.0.0/16"}, format="json")
    assert r.status_code == 400 and "attestation" in r.data
    r = c.post("/api/authorised-networks/", {"cidr": "192.168.0.0/16", "attestation": True}, format="json")
    assert r.status_code == 201 and r.data["attested_by_email"] == owner.email
    assert c.post("/api/authorised-networks/", {"cidr": "127.0.0.0/24", "attestation": True}, format="json").status_code == 400
    assert c.post("/api/authorised-networks/", {"cidr": "0.0.0.0/0", "attestation": True}, format="json").status_code == 400
    assert AuditLog.objects.filter(action="network.authorised", organization=org).exists()


def test_membership_management_rules(org, owner):
    admin = make_member(org, Role.ADMIN, email="admin@example.com")
    make_member(make_org("Elsewhere"), Role.VIEWER, email="newbie@example.com")
    ac = client_for(admin, org)
    assert ac.post("/api/members/", {"email": "newbie@example.com", "role": "owner"}, format="json").status_code == 400
    r = ac.post("/api/members/", {"email": "newbie@example.com", "role": "operator"}, format="json")
    assert r.status_code == 201
    owner_membership = Membership.objects.get(organization=org, user=owner)
    assert ac.delete(f"/api/members/{owner_membership.pk}/").status_code == 403
    oc = client_for(owner, org)
    r = oc.delete(f"/api/members/{owner_membership.pk}/")
    assert r.status_code == 400  # last owner


def test_device_quota_enforced(owner):
    small = make_org("Tiny", max_devices=1)
    make_member(small, Role.OWNER, email="tiny@example.com")
    from apps.accounts.models import User

    c = client_for(User.objects.get(email="tiny@example.com"), small)
    assert c.post("/api/devices/", {"name": "a", "management_ip": "10.0.0.1"}, format="json").status_code == 201
    r = c.post("/api/devices/", {"name": "b", "management_ip": "10.0.0.2"}, format="json")
    assert r.status_code == 400 and "limit" in str(r.data)


def test_audit_log_is_tenant_scoped_and_immutable(api, org, other_org, other_owner):
    api.post("/api/devices/", {"name": "edge", "management_ip": "10.2.0.1"}, format="json")
    assert Device.objects.filter(organization=org).count() == 1
    entries = api.get("/api/audit-logs/").data["results"]
    assert any(e["action"] == "device.created" for e in entries)
    assert client_for(other_owner, other_org).get("/api/audit-logs/").data["count"] == 0
    entry = AuditLog.objects.first()
    with pytest.raises(RuntimeError):
        entry.save()
    with pytest.raises(RuntimeError):
        entry.delete()
