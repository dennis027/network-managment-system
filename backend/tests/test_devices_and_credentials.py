import logging

import pytest
from django.db import connection

from apps.core.logging import RedactSecretsFilter, redact
from apps.devices.models import CredentialProfile, Device
from apps.monitoring.models import PollState

pytestmark = pytest.mark.django_db


def test_register_device_in_scope_creates_poll_schedule(api, org, snmp_cred):
    r = api.post(
        "/api/devices/",
        {"name": "core-1", "management_ip": "10.10.0.1", "snmp_credential": snmp_cred.pk, "tags": ["core", "nairobi", "core"]},
        format="json",
    )
    assert r.status_code == 201, r.data
    assert r.data["tags"] == ["core", "nairobi"]
    assert r.data["status"] == "unknown"
    collectors = set(PollState.objects.filter(device_id=r.data["id"]).values_list("collector", flat=True))
    assert collectors == {"icmp", "snmp"}  # no RouterOS credential → no API polling


@pytest.mark.parametrize(
    "ip,expected",
    [
        ("10.20.30.40", 201),
        ("192.168.1.1", 400),  # not authorised for this org
        ("127.0.0.1", 400),  # loopback denied platform-wide
        ("169.254.169.254", 400),  # cloud metadata
        ("::ffff:127.0.0.1", 400),  # v4-mapped loopback
        ("router.example.com", 400),  # hostnames are not polling targets
    ],
)
def test_device_ip_scope_enforced(api, ip, expected):
    r = api.post("/api/devices/", {"name": "x", "management_ip": ip}, format="json")
    assert r.status_code == expected, r.data


def test_duplicate_ip_rejected_within_org(api, device):
    r = api.post("/api/devices/", {"name": "dup", "management_ip": device.management_ip}, format="json")
    assert r.status_code == 400


def test_routeros_credential_enables_api_polling_and_sets_vendor(api):
    cred = api.post(
        "/api/credentials/",
        {"name": "ros", "kind": "routeros", "options": {"tls_verify": "fingerprint", "tls_fingerprint": "AB:" * 31 + "AB"},
         "secret": {"username": "nms", "password": "pw-123456"}},
        format="json",
    )
    assert cred.status_code == 201, cred.data
    r = api.post("/api/devices/", {"name": "ccr", "management_ip": "10.0.0.9", "routeros_credential": cred.data["id"]}, format="json")
    assert r.data["vendor"] == "mikrotik"
    assert PollState.objects.filter(device_id=r.data["id"], collector="routeros", enabled=True).exists()


def test_pausing_monitoring_disables_schedules(api, device):
    from apps.devices.services import sync_poll_states

    sync_poll_states(device)
    r = api.patch(f"/api/devices/{device.pk}/", {"monitoring_enabled": False}, format="json")
    assert r.data["status"] == "paused" or Device.objects.get(pk=device.pk).status == "paused"
    assert not PollState.objects.filter(device=device, enabled=True).exists()
    api.patch(f"/api/devices/{device.pk}/", {"monitoring_enabled": True}, format="json")
    assert PollState.objects.filter(device=device, enabled=True, collector="icmp").exists()


def test_profile_minimum_intervals(api):
    r = api.post("/api/monitoring-profiles/", {"name": "aggressive", "snmp_interval": 5}, format="json")
    assert r.status_code == 400


# ---- credentials --------------------------------------------------------------------------------------
def test_secrets_encrypted_at_rest_and_never_returned(api):
    r = api.post(
        "/api/credentials/",
        {"name": "v3", "kind": "snmp_v3", "options": {"security_level": "authPriv", "auth_protocol": "sha256", "priv_protocol": "aes256"},
         "secret": {"username": "nmsuser", "auth_password": "auth-Secret-99", "priv_password": "priv-Secret-99"}},
        format="json",
    )
    assert r.status_code == 201, r.data
    body = str(r.data)
    assert "auth-Secret-99" not in body and "priv-Secret-99" not in body and "nmsuser" not in body
    assert r.data["secret_fields_set"] == ["auth_password", "priv_password", "username"]
    assert r.data["options"]["auth_protocol"] == "SHA256"
    with connection.cursor() as cur:
        cur.execute("SELECT secret FROM devices_credentialprofile WHERE id=%s", [r.data["id"]])
        raw = cur.fetchone()[0]
    assert raw.startswith("gAAAA") and "auth-Secret-99" not in raw
    listed = api.get("/api/credentials/")
    assert "auth-Secret-99" not in str(listed.data)
    assert CredentialProfile.objects.get(pk=r.data["id"]).secret["auth_password"] == "auth-Secret-99"


def test_secret_update_merge_semantics(api, snmp_cred):
    r = api.patch(f"/api/credentials/{snmp_cred.pk}/", {"name": "renamed"}, format="json")
    assert r.status_code == 200
    snmp_cred.refresh_from_db()
    assert snmp_cred.secret == {"community": "n0c-r34d"}  # untouched
    api.patch(f"/api/credentials/{snmp_cred.pk}/", {"secret": {"community": "new-c0mm"}}, format="json")
    snmp_cred.refresh_from_db()
    assert snmp_cred.secret == {"community": "new-c0mm"}
    assert api.patch(f"/api/credentials/{snmp_cred.pk}/", {"kind": "routeros"}, format="json").status_code == 400


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"kind": "snmp_v3", "options": {"security_level": "authPriv"}, "secret": {"username": "u", "auth_password": "short", "priv_password": "longenough1"}}, "auth_password"),
        ({"kind": "routeros", "options": {"transport": "tls", "tls_verify": "fingerprint"}, "secret": {"username": "u", "password": "p"}}, "tls_fingerprint"),
        ({"kind": "routeros", "options": {"transport": "tls", "tls_verify": "ca", "ca_pem": "nope"}, "secret": {"username": "u", "password": "p"}}, "ca_pem"),
        ({"kind": "snmp_v2c", "options": {}, "secret": {}}, "community"),
    ],
)
def test_credential_validation(api, payload, field):
    r = api.post("/api/credentials/", {"name": "c", **payload}, format="json")
    assert r.status_code == 400 and field in str(r.data)


def test_insecure_credentials_are_flagged(api):
    r = api.post("/api/credentials/", {"name": "legacy", "kind": "snmp_v2c", "secret": {"community": "public"}}, format="json")
    assert any("clear text" in w for w in r.data["security_warnings"])
    assert any("Default community" in w for w in r.data["security_warnings"])
    r = api.post("/api/credentials/", {"name": "plain-ros", "kind": "routeros", "options": {"transport": "plain"}, "secret": {"username": "u", "password": "p"}}, format="json")
    assert r.data["options"]["port"] == 8728
    assert any("8728" in w for w in r.data["security_warnings"])


def test_credential_in_use_cannot_be_deleted(api, snmp_cred, device):
    device.snmp_credential = snmp_cred
    device.save()
    assert api.delete(f"/api/credentials/{snmp_cred.pk}/").status_code == 409


def test_credential_audit_never_contains_secret(api, snmp_cred):
    from apps.audit.models import AuditLog

    api.patch(f"/api/credentials/{snmp_cred.pk}/", {"secret": {"community": "Sup3r-Secret"}}, format="json")
    entry = AuditLog.objects.filter(action="credential.updated").latest("created_at")
    assert "Sup3r-Secret" not in str(entry.metadata)
    assert "secret(updated)" in entry.metadata["fields"]


# ---- log redaction ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "line",
    [
        "<--- '=password=hunter2'",
        "connecting with password=hunter2 to 10.0.0.1",
        "{'community': 'hunter2', 'port': 161}",
        "Authorization: Bearer hunter2.token.value",
    ],
)
def test_redaction(line):
    assert "hunter2" not in redact(line)


def test_redaction_filter_rewrites_records():
    record = logging.LogRecord("librouteros", logging.DEBUG, __file__, 1, "<--- %r", ("=password=hunter2",), None)
    RedactSecretsFilter().filter(record)
    assert "hunter2" not in record.getMessage()


def test_encryption_key_rotation(snmp_cred, settings):
    """Prepend a new key, rotate, drop the old key: secrets must still decrypt."""
    from cryptography.fernet import Fernet
    from django.core.management import call_command

    from apps.core import crypto

    old_keys = list(settings.FIELD_ENCRYPTION_KEYS)
    new_key = Fernet.generate_key().decode()
    settings.FIELD_ENCRYPTION_KEYS = [new_key] + old_keys
    crypto._fernet.cache_clear()
    call_command("rotate_encryption_keys", stdout=open("/dev/null", "w"))
    settings.FIELD_ENCRYPTION_KEYS = [new_key]
    crypto._fernet.cache_clear()
    try:
        assert CredentialProfile.objects.get(pk=snmp_cred.pk).secret == {"community": "n0c-r34d"}
    finally:
        settings.FIELD_ENCRYPTION_KEYS = old_keys
        crypto._fernet.cache_clear()
