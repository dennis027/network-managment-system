import pyotp
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.devices.models import MonitoringProfile
from apps.organizations.models import Membership, Role

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def register(client, email="noc@example.com", org="Kilimani Fibre"):
    return client.post(
        "/api/auth/register/",
        {"email": email, "password": PASSWORD, "organization_name": org, "organization_kind": "isp"},
        format="json",
    )


def test_register_creates_user_org_owner_and_default_profile():
    c = APIClient()
    r = register(c)
    assert r.status_code == 201, r.data
    assert r.data["access"] and r.data["refresh"]
    user = User.objects.get(email="noc@example.com")
    m = Membership.objects.get(user=user)
    assert m.role == Role.OWNER and m.organization.kind == "isp"
    assert MonitoringProfile.objects.filter(organization=m.organization, is_default=True).exists()
    assert user.password.startswith("md5$") or user.password.startswith("argon2")  # tests use a fast hasher


def test_register_rejects_weak_password_and_duplicate_email():
    c = APIClient()
    r = c.post("/api/auth/register/", {"email": "a@example.com", "password": "password", "organization_name": "X"}, format="json")
    assert r.status_code == 400
    register(c, email="dup@example.com")
    r = register(c, email="dup@example.com", org="Other")
    assert r.status_code == 400
    assert "Unable to register" in str(r.data)


def test_argon2_is_the_production_hasher():
    from config import settings as s

    # The module-level list before the test override must start with Argon2.
    import inspect

    src = inspect.getsource(s)
    assert '"django.contrib.auth.hashers.Argon2PasswordHasher",\n    "django.contrib.auth.hashers.PBKDF2PasswordHasher"' in src


def test_login_and_me_and_logout_blacklists_refresh():
    c = APIClient()
    register(c)
    r = c.post("/api/auth/login/", {"email": "NOC@example.com", "password": PASSWORD}, format="json")
    assert r.status_code == 200
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
    me = c.get("/api/auth/me/")
    assert me.status_code == 200 and me.data["organizations"][0]["role"] == "owner"
    refresh = r.data["refresh"]
    assert c.post("/api/auth/logout/", {"refresh": refresh}, format="json").status_code == 204
    assert APIClient().post("/api/auth/refresh/", {"refresh": refresh}, format="json").status_code == 401


def test_bad_login_is_audited_and_generic():
    c = APIClient()
    register(c)
    r = c.post("/api/auth/login/", {"email": "noc@example.com", "password": "wrong"}, format="json")
    assert r.status_code == 401 and r.data["detail"] == "Invalid credentials"
    r2 = c.post("/api/auth/login/", {"email": "ghost@example.com", "password": "wrong"}, format="json")
    assert r2.data == r.data
    assert AuditLog.objects.filter(action="auth.login_failed").count() == 2


def test_mfa_enrolment_two_step_login_and_replay_protection():
    c = APIClient()
    tokens = register(c).data
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    setup = c.post("/api/auth/mfa/setup/")
    secret = setup.data["secret"]
    assert setup.data["qr_svg"].startswith("data:image/svg+xml")
    assert c.post("/api/auth/mfa/confirm/", {"code": "000000"}, format="json").status_code == 400
    assert c.post("/api/auth/mfa/confirm/", {"code": pyotp.TOTP(secret).now()}, format="json").status_code == 200
    user = User.objects.get(email="noc@example.com")
    assert user.mfa_enabled
    # stored encrypted, never plaintext in the column
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT mfa_secret FROM accounts_user WHERE email=%s", ["noc@example.com"])
        assert secret not in cur.fetchone()[0]

    anon = APIClient()
    step1 = anon.post("/api/auth/login/", {"email": "noc@example.com", "password": PASSWORD}, format="json")
    assert step1.data["mfa_required"] and "access" not in step1.data
    # The code used to confirm enrolment cannot be replayed in the same time step.
    user.refresh_from_db()
    import time

    totp = pyotp.TOTP(secret)
    next_code = totp.at(int(time.time()) + 30)  # next step (within ±1 window)
    replay = anon.post("/api/auth/login/mfa/", {"mfa_token": step1.data["mfa_token"], "code": totp.now()}, format="json")
    assert replay.status_code == 401
    ok = anon.post("/api/auth/login/mfa/", {"mfa_token": step1.data["mfa_token"], "code": next_code}, format="json")
    assert ok.status_code == 200 and ok.data["access"]
    again = anon.post("/api/auth/login/mfa/", {"mfa_token": step1.data["mfa_token"], "code": next_code}, format="json")
    assert again.status_code == 401


def test_mfa_token_is_tamper_proof():
    c = APIClient()
    r = c.post("/api/auth/login/mfa/", {"mfa_token": "forged:token", "code": "123456"}, format="json")
    assert r.status_code == 401


def test_unauthenticated_api_access_is_denied(db):
    assert APIClient().get("/api/devices/").status_code == 401
