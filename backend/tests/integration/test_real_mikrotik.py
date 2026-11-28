"""Integration test against a REAL MikroTik (or CHR) in an isolated lab. Never point this at production.

    MIKROTIK_TEST_HOST=192.0.2.10 MIKROTIK_TEST_USER=nms MIKROTIK_TEST_PASSWORD=... \
    MIKROTIK_TEST_TRANSPORT=tls MIKROTIK_TEST_FINGERPRINT=<sha256> \
    MIKROTIK_TEST_SNMP_COMMUNITY=... pytest -m hardware tests/integration
"""
import os

import pytest

from apps.monitoring.collectors import routeros, snmp

pytestmark = pytest.mark.hardware
HOST = os.environ.get("MIKROTIK_TEST_HOST")
skip = pytest.mark.skipif(not HOST, reason="MIKROTIK_TEST_HOST not set")


@skip
def test_routeros_api_read_only_poll():
    transport = os.environ.get("MIKROTIK_TEST_TRANSPORT", "tls")
    opts = {"transport": transport, "port": int(os.environ.get("MIKROTIK_TEST_PORT", 8729 if transport == "tls" else 8728))}
    if transport == "tls":
        if os.environ.get("MIKROTIK_TEST_FINGERPRINT"):
            opts.update(tls_verify="fingerprint", tls_fingerprint=os.environ["MIKROTIK_TEST_FINGERPRINT"].lower().replace(":", ""))
        else:
            opts.update(tls_verify="none")
    r = routeros.poll(HOST, opts, {"username": os.environ["MIKROTIK_TEST_USER"], "password": os.environ["MIKROTIK_TEST_PASSWORD"]})
    assert r.facts["vendor"] == "mikrotik" and r.facts["os_version"].startswith("RouterOS")
    assert r.uptime_seconds and r.uptime_seconds > 0
    assert "cpu.load_pct" in r.metrics and "mem.used_pct" in r.metrics
    assert r.interfaces and all(i.counter_bits == 64 for i in r.interfaces)


@skip
@pytest.mark.skipif(not os.environ.get("MIKROTIK_TEST_SNMP_COMMUNITY"), reason="no SNMP community given")
def test_snmp_poll():
    r = snmp.poll(HOST, "snmp_v2c", {"port": 161}, {"community": os.environ["MIKROTIK_TEST_SNMP_COMMUNITY"]})
    assert r.facts["vendor"] == "mikrotik"
    assert any(i.counter_bits == 64 for i in r.interfaces)
