import os
import tempfile

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.devices.models import CredentialProfile, Device, MonitoringProfile
from apps.organizations.models import AuthorisedNetwork, Membership, Organization, Role
from devtools import fake_routeros

PASSWORD = "Corr3ct-Horse-Battery!"


@pytest.fixture(autouse=True)
def _clear_cache():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


def make_org(name="Acme ISP", cidrs=("10.0.0.0/8",), max_devices=100, plan="enterprise"):
    org = Organization.objects.create(name=name, max_devices=max_devices, plan=plan)
    MonitoringProfile.create_default(org)
    for cidr in cidrs:
        AuthorisedNetwork.objects.create(organization=org, cidr=cidr)
    return org


def make_member(org, role=Role.OWNER, email=None):
    email = email or f"{role}-{org.slug}@example.com"
    user = User.objects.filter(email=email).first() or User.objects.create_user(email, PASSWORD)
    Membership.objects.create(organization=org, user=user, role=role)
    return user


def client_for(user, org=None):
    c = APIClient()
    c.force_authenticate(user)
    if org is not None:
        c.credentials(HTTP_X_ORGANIZATION_ID=str(org.pk))
    return c


@pytest.fixture
def org(db):
    return make_org()


@pytest.fixture
def owner(org):
    return make_member(org, Role.OWNER)


@pytest.fixture
def api(owner, org):
    return client_for(owner, org)


@pytest.fixture
def other_org(db):
    return make_org("Rival Networks", cidrs=("10.0.0.0/8",))


@pytest.fixture
def other_owner(other_org):
    return make_member(other_org, Role.OWNER)


@pytest.fixture
def snmp_cred(org):
    return CredentialProfile.objects.create(organization=org, name="core-v2c", kind="snmp_v2c", options={"port": 161}, secret={"community": "n0c-r34d"})


@pytest.fixture
def device(org):
    return Device.objects.create(
        organization=org, name="core-rtr-1", management_ip="10.1.1.1", monitoring_profile=MonitoringProfile.objects.get(organization=org)
    )


# ---- RouterOS API simulator -------------------------------------------------------------------------
@pytest.fixture
def loopback_allowed(settings):
    """Tests run simulators on 127.0.0.1, which production denies. Lift that for the test only."""
    settings.MONITORING_DENY_CIDRS = [c for c in settings.MONITORING_DENY_CIDRS if not c.startswith("127.")]
    return settings


@pytest.fixture
def ros_server():
    server = fake_routeros.FakeRouterOSServer(("127.0.0.1", 0), "nms", "s3cret-pass")
    server.start_background()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def ros_tls_server():
    d = tempfile.mkdtemp()
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    fingerprint = fake_routeros.generate_self_signed(cert, key)
    server = fake_routeros.FakeRouterOSServer(("127.0.0.1", 0), "nms", "s3cret-pass", ssl_context=fake_routeros.make_tls_context(cert, key))
    server.fingerprint = fingerprint
    server.cert_pem = open(cert).read()
    server.start_background()
    yield server
    server.shutdown()
    server.server_close()
