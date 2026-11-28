"""RouterOS collector against the protocol-level simulator (real librouteros client, real sockets)."""
import pytest

from apps.monitoring.collectors import routeros
from apps.monitoring.collectors.base import AuthenticationError, CollectorError
from devtools import fake_routeros

CREDS = {"username": "nms", "password": "s3cret-pass"}


def test_plain_api_poll_reads_everything(ros_server):
    r = routeros.poll("127.0.0.1", {"port": ros_server.server_address[1], "transport": "plain"}, CREDS)
    assert r.facts["vendor"] == "mikrotik" and r.facts["model"] == "CCR2004-16G-2S+"
    assert r.facts["os_version"].startswith("RouterOS 7.") and r.facts["serial_number"] == "HE10A1B2C3D"
    assert r.uptime_seconds >= 3 * 86400
    m = r.metrics
    assert 0 <= m["cpu.load_pct"] <= 100 and 0 < m["mem.used_pct"] < 100
    assert m["ppp.pppoe_sessions"] >= 40 and m["ppp.l2tp_sessions"] == 1
    assert m["dhcp.bound_leases"] == 51  # every 7th lease is 'waiting'
    assert m["wireless.clients"] == 12  # v7 wifi menu missing → fell back to wireless package
    assert m["wireguard.peers_active"] == 1 and m["wireguard.peers_total"] == 2
    assert "temperature.c" in m and "firewall.connections" in m
    wan = next(i for i in r.interfaces if i.name == "ether1-wan")
    assert wan.counter_bits == 64 and wan.in_octets > 0 and wan.oper_up and wan.description == "Upstream ISP"
    assert next(i for i in r.interfaces if i.name == "ether3").oper_up is False


def test_collector_only_issues_read_commands(ros_server):
    routeros.poll("127.0.0.1", {"port": ros_server.server_address[1], "transport": "plain"}, CREDS)
    assert ros_server.commands and all(c.endswith("/print") for c in ros_server.commands)


def test_tls_with_pinned_fingerprint(ros_tls_server):
    opts = {"port": ros_tls_server.server_address[1], "transport": "tls", "tls_verify": "fingerprint", "tls_fingerprint": ros_tls_server.fingerprint}
    assert routeros.poll("127.0.0.1", opts, CREDS).facts["sys_name"] == "lab-ccr"


def test_tls_with_ca_pem(ros_tls_server):
    opts = {"port": ros_tls_server.server_address[1], "transport": "tls", "tls_verify": "ca", "ca_pem": ros_tls_server.cert_pem}
    assert routeros.poll("127.0.0.1", opts, CREDS).facts["vendor"] == "mikrotik"


def test_tls_fingerprint_mismatch_refuses_before_sending_credentials(ros_tls_server):
    opts = {"port": ros_tls_server.server_address[1], "transport": "tls", "tls_verify": "fingerprint", "tls_fingerprint": "0" * 64}
    with pytest.raises(CollectorError, match="fingerprint mismatch"):
        routeros.poll("127.0.0.1", opts, CREDS)
    assert ros_tls_server.commands == []


def test_bad_password_is_authentication_error(ros_server):
    with pytest.raises(AuthenticationError):
        routeros.poll("127.0.0.1", {"port": ros_server.server_address[1], "transport": "plain"}, {"username": "nms", "password": "nope"})


def test_closed_port_is_collector_error():
    with pytest.raises(CollectorError):
        routeros.poll("127.0.0.1", {"port": 1, "transport": "plain"}, CREDS, timeout=2)


def test_routeros_v6_output_shapes():
    server = fake_routeros.FakeRouterOSServer(("127.0.0.1", 0), "nms", "pw", router=fake_routeros.SimulatedRouter(routeros_v6=True))
    server.start_background()
    try:
        r = routeros.poll("127.0.0.1", {"port": server.server_address[1], "transport": "plain"}, {"username": "nms", "password": "pw"})
        assert r.facts["os_version"].startswith("RouterOS 6.49") and "temperature.c" in r.metrics
    finally:
        server.shutdown()
        server.server_close()
