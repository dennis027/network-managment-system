"""Phase 4: detail tables, security-visibility events, queues, topology, config backups, checks, flows."""
import struct
import time
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.checks import probes
from apps.checks.models import CheckResult, ServiceCheck
from apps.checks.tasks import run_check
from apps.configs import ssh
from apps.configs.models import ConfigBackup
from apps.configs.tasks import backup_device
from apps.devices.models import CredentialProfile, Device, DeviceEvent, Interface, MonitoringProfile
from apps.devices.services import sync_poll_states
from apps.flows import parsers
from apps.flows.aggregate import Aggregator
from apps.flows.management.commands.flow_collector import State
from apps.flows.models import FlowSummary, FlowTalker
from apps.monitoring import tasks
from apps.monitoring.collectors import routeros
from apps.network import topology
from apps.network.models import DhcpLease, KnownMac, Neighbor, PPPSession, RouterState, WirelessClient
from apps.organizations.models import AuthorisedNetwork
from devtools.fake_ssh import FakeSSHServer

pytestmark = pytest.mark.django_db
CREDS = {"username": "nms", "password": "s3cret-pass"}


@pytest.fixture
def ros_device(org, loopback_allowed, ros_server):
    AuthorisedNetwork.objects.create(organization=org, cidr="127.0.0.0/8")
    cred = CredentialProfile.objects.create(organization=org, name="ros", kind="routeros",
                                            options={"transport": "plain", "port": ros_server.server_address[1]}, secret=CREDS)
    d = Device.objects.create(organization=org, name="edge-ccr", management_ip="127.0.0.1", routeros_credential=cred,
                              monitoring_profile=MonitoringProfile.objects.get(organization=org))
    sync_poll_states(d)
    return d


# ---- RouterOS detail ---------------------------------------------------------------------------------
def test_collector_reads_queues_visibility_arp_neighbours(ros_server):
    r = routeros.poll("127.0.0.1", {"port": ros_server.server_address[1], "transport": "plain"}, CREDS)
    q = next(i for i in r.interfaces if i.name == "queue:customer000")
    assert q.if_type == "simple-queue" and q.speed_bps == 20_000_000 and q.description == "192.168.88.10/32"
    st = r.extra["router_state"]
    assert st["filter_rules"] == 2 and st["nat_rules"] == 1 and st["routes"] == 12 and st["address_list_entries"] == 7
    assert len(st["firewall_sha256"]) == 64
    assert r.extra["neighbors"][0]["remote_address"] == "172.31.250.10" and r.extra["neighbors"][0]["local_interface"] == "ether2"
    assert any(a["mac"] == "02:00:00:00:01:00" for a in r.extra["arp"])
    assert any(s["service"] == "wireguard" and s["name"] == "roadwarrior-anna" for s in r.extra["ppp_sessions"])
    assert all(c.endswith("/print") for c in ros_server.commands)


def test_firewall_hash_ignores_counters():
    a = [{"chain": "input", "action": "drop", "bytes": "10", "packets": "1"}]
    b = [{"chain": "input", "action": "drop", "bytes": "99999", "packets": "500"}]
    c = [{"chain": "input", "action": "accept", "bytes": "10", "packets": "1"}]
    assert routeros._rules_hash(a) == routeros._rules_hash(b) != routeros._rules_hash(c)


def test_poll_populates_tables_and_baseline_has_no_noise(ros_device, ros_server):
    assert tasks.poll_routeros(str(ros_device.pk)) == "ok"
    assert PPPSession.objects.filter(device=ros_device, active=True, service="pppoe").count() >= 40
    assert WirelessClient.objects.filter(device=ros_device, active=True).count() == 12
    assert DhcpLease.objects.filter(device=ros_device).count() == 60
    assert KnownMac.objects.filter(organization=ros_device.organization).count() >= 60
    assert RouterState.objects.get(device=ros_device).filter_rules == 2
    assert Interface.objects.filter(device=ros_device, if_type="simple-queue").count() == 5
    # first poll is a baseline: no new-MAC / VPN events
    assert not DeviceEvent.objects.filter(device=ros_device, kind__in=["new_mac", "vpn_connected"]).exists()


def test_security_events_on_changes(ros_device, ros_server):
    tasks.poll_routeros(str(ros_device.pk))
    router = ros_server.router
    router.firewall_filter.append({".id": "*3", "chain": "input", "action": "accept", "dst-port": "22", "protocol": "tcp"})
    router.vpn_users = ["new-contractor"]  # branch-office disconnects, new-contractor connects
    router.extra_arp.append({".id": "*99", "address": "192.168.88.250", "mac-address": "DE:AD:BE:EF:00:01", "interface": "bridge-lan"})
    tasks.poll_routeros(str(ros_device.pk))
    kinds = {e.kind: e for e in DeviceEvent.objects.filter(device=ros_device)}
    assert "firewall_change" in kinds and "3 filter" in kinds["firewall_change"].message
    assert "vpn_connected" in kinds and "new-contractor" in kinds["vpn_connected"].message
    assert "vpn_disconnected" in kinds and "branch-office" in kinds["vpn_disconnected"].message
    assert "new_mac" in kinds and "de:ad:be:ef:00:01" in kinds["new_mac"].message
    ended = PPPSession.objects.get(device=ros_device, name="branch-office")
    assert not ended.active and ended.ended_at is not None


def test_queue_rates_and_byte_volume(ros_device, ros_server):
    tasks.poll_routeros(str(ros_device.pk))
    time.sleep(1.1)
    tasks.poll_routeros(str(ros_device.pk))
    q = Interface.objects.get(device=ros_device, name="queue:customer000")
    assert q.in_bps == pytest.approx(40_000 * 8, rel=0.2) and q.out_bps == pytest.approx(160_000 * 8, rel=0.2)
    from apps.monitoring.models import MetricSample

    assert MetricSample.objects.filter(interface=q, name="if.out_bytes").exists()


# ---- topology ------------------------------------------------------------------------------------------
def _dev(org, name, ip, status="up"):
    return Device.objects.create(organization=org, name=name, management_ip=ip, status=status,
                                 monitoring_profile=MonitoringProfile.objects.get(organization=org))


def _link(a, b):
    Neighbor.objects.create(organization=a.organization, device=a, protocol="lldp", local_interface="e1", remote_name=b.name,
                            remote_device=b, last_seen=timezone.now())


def test_topology_root_cause(org):
    core = _dev(org, "core", "10.0.0.1")
    agg = _dev(org, "agg", "10.0.0.2", "down")
    acc1 = _dev(org, "acc1", "10.0.0.3", "down")
    acc2 = _dev(org, "acc2", "10.0.0.4", "down")
    lonely = _dev(org, "lonely", "10.0.0.9", "down")
    _link(core, agg)
    _link(agg, acc1)
    _link(acc1, acc2)
    g = topology.build(org)
    nodes = {n["name"]: n for n in g["nodes"]}
    assert nodes["agg"]["root_cause"] and not nodes["acc1"]["root_cause"] and not nodes["acc2"]["root_cause"]
    assert nodes["acc1"]["impacted_by"] == str(agg.pk) and nodes["acc2"]["impacted_by"] == str(agg.pk)
    assert nodes["lonely"]["root_cause"]
    assert len(g["edges"]) == 3 and all(e["status"] == "down" for e in g["edges"] if e["source"] != str(core.pk) or True)


def test_neighbour_resolution_and_topology_api(api, org):
    from apps.network.ingest import _neighbours

    a = _dev(org, "rtr-a", "10.1.0.1")
    b = _dev(org, "rtr-b", "10.1.0.2")
    b.sys_name = "B-IDENTITY"
    b.save()
    _neighbours(a, "routeros", [{"protocol": "mndp", "local_interface": "ether1", "remote_name": "B-IDENTITY", "remote_address": "",
                                 "remote_mac": "", "remote_port": "ether9", "remote_platform": ""}], timezone.now())
    assert Neighbor.objects.get(device=a).remote_device == b
    g = api.get("/api/topology/").data
    assert len(g["edges"]) == 1
    assert api.put("/api/topology/", {"positions": {str(a.pk): {"x": 10, "y": 20}}}, format="json").data == {"saved": 1}
    assert api.get("/api/topology/").data["positions"][str(a.pk)] == {"x": 10.0, "y": 20.0}
    r = api.post("/api/manual-links/", {"a_device": str(a.pk), "b_device": str(a.pk)}, format="json")
    assert r.status_code == 400


def test_known_mac_trust_only_field_writable(api, org):
    k = KnownMac.objects.create(organization=org, mac_address="aa:bb:cc:dd:ee:ff", first_seen=timezone.now(), last_seen=timezone.now(), source="arp")
    r = api.patch(f"/api/known-macs/{k.pk}/", {"trusted": True, "mac_address": "11:11:11:11:11:11"}, format="json")
    assert r.status_code == 200
    k.refresh_from_db()
    assert k.trusted and k.mac_address == "aa:bb:cc:dd:ee:ff"


# ---- SNMP LLDP/ARP parsing --------------------------------------------------------------------------------
def test_snmp_lldp_and_arp_parsing():
    import asyncio

    from apps.monitoring.collectors import snmp
    from tests.test_collectors_unit import FakeSnmp

    agent = FakeSnmp(
        {snmp.SYS_DESCR: b"RouterOS x", snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.14988.1"},
        {
            snmp.IF_X_TABLE: {"1.2": b"ether2"},
            snmp.LLDP_LOC_PORT: {"4.2": b"ether2"},
            snmp.LLDP_REM: {"5.0.2.1": b"\x4c\x5e\x0c\x99\xaa\x01", "7.0.2.1": b"ether7", "9.0.2.1": b"dist-sw"},
            snmp.LLDP_REM_MAN_ADDR: {"3.0.2.1.1.4.10.0.0.7": 2},
            snmp.CDP_CACHE: {"4.2.1": b"\x0a\x00\x00\x08", "6.2.1": b"cisco-sw", "7.2.1": b"Gi0/1", "8.2.1": b"WS-C2960"},
            snmp.ARP_PHYS: {"2.192.168.1.20": b"\x02\xaa\xbb\xcc\x00\x14"},
        },
    )
    r = asyncio.run(snmp.collect(agent))
    lldp = next(n for n in r.extra["neighbors"] if n["protocol"] == "lldp")
    assert lldp == {"protocol": "lldp", "local_interface": "ether2", "remote_name": "dist-sw", "remote_address": "10.0.0.7",
                    "remote_mac": "4c:5e:0c:99:aa:01", "remote_port": "ether7", "remote_platform": ""}
    cdp = next(n for n in r.extra["neighbors"] if n["protocol"] == "cdp")
    assert cdp["remote_address"] == "10.0.0.8" and cdp["local_interface"] == "ether2" and cdp["remote_port"] == "Gi0/1"
    assert r.extra["arp"] == [{"address": "192.168.1.20", "mac": "02:aa:bb:cc:00:14", "interface": "ether2"}]


# ---- SSH config backups -------------------------------------------------------------------------------
@pytest.fixture
def ssh_server():
    s = FakeSSHServer(username="nms", password="ssh-pass").start_background()
    yield s
    s.shutdown()


@pytest.fixture
def ssh_device(org, loopback_allowed, ssh_server):
    AuthorisedNetwork.objects.create(organization=org, cidr="127.0.0.0/8")
    cred = CredentialProfile.objects.create(organization=org, name="ssh", kind="ssh", options={"port": ssh_server.port, "host_key_sha256": ""},
                                            secret={"username": "nms", "password": "ssh-pass"})
    d = Device.objects.create(organization=org, name="ccr-ssh", management_ip="127.0.0.1", vendor="mikrotik", os_version="RouterOS 7.16",
                              ssh_credential=cred, monitoring_profile=MonitoringProfile.objects.get(organization=org))
    sync_poll_states(d)
    return d


def test_config_backup_tofu_change_detection_and_dedup(ssh_device, ssh_server):
    assert backup_device(str(ssh_device.pk)) == "ok"
    ssh_device.refresh_from_db()
    assert ssh_device.ssh_host_key_sha256 == ssh_server.fingerprint()  # pinned on first use
    assert ssh_server.commands == ["/export"]
    first = ConfigBackup.objects.get(device=ssh_device)
    assert "by RouterOS" not in first.content and not first.changed  # volatile header stripped

    ssh_server.config_text = ssh_server.config_text.replace("# 2024-11-25 10:00:00", "# 2024-11-26 11:11:11")
    backup_device(str(ssh_device.pk))
    assert ConfigBackup.objects.filter(device=ssh_device).count() == 1  # only the timestamp changed → no new version

    ssh_server.config_text += "/ip service\nset telnet disabled=no\n"
    backup_device(str(ssh_device.pk))
    latest = ConfigBackup.objects.filter(device=ssh_device).first()
    assert latest.changed and latest.lines_added == 2 and "+set telnet disabled=no" in latest.diff
    assert DeviceEvent.objects.filter(device=ssh_device, kind="config_change").exists()


def test_config_backup_refuses_changed_host_key(ssh_device, ssh_server):
    Device.objects.filter(pk=ssh_device.pk).update(ssh_host_key_sha256="0" * 64)
    assert backup_device(str(ssh_device.pk)) == "host-key-mismatch"
    assert ssh_server.commands == []  # never authenticated / executed
    assert DeviceEvent.objects.filter(device=ssh_device, kind="host_key_changed", severity="critical").exists()


def test_config_backup_bad_password(ssh_device):
    ssh_device.ssh_credential.secret = {"username": "nms", "password": "wrong"}
    ssh_device.ssh_credential.save()
    assert backup_device(str(ssh_device.pk)) == "failed"


def test_v6_export_hides_sensitive():
    assert ssh.command_for("mikrotik", "RouterOS 6.49") == "/export hide-sensitive"
    assert ssh.command_for("cisco") == "show running-config"
    from apps.monitoring.collectors.base import CollectorError

    with pytest.raises(CollectorError):
        ssh.command_for("unknown")


def test_config_api_admin_only(api, org, ssh_device, ssh_server):
    from apps.organizations.models import Role
    from tests.conftest import client_for, make_member

    backup_device(str(ssh_device.pk))
    b = ConfigBackup.objects.get(device=ssh_device)
    assert "content" in api.get(f"/api/config-backups/{b.pk}/").data
    viewer = client_for(make_member(org, Role.VIEWER, email="v@example.com"), org)
    assert viewer.get("/api/config-backups/").status_code == 403


# ---- service checks -------------------------------------------------------------------------------------
def test_check_scope_rules(settings):
    assert probes.resolve_in_scope("10.1.2.3", ["10.0.0.0/8"]) == "10.1.2.3"
    assert probes.resolve_in_scope("8.8.8.8", []) == "8.8.8.8"  # public internet is allowed
    for bad in ("192.168.5.5", "127.0.0.1", "169.254.169.254"):
        with pytest.raises(probes.ScopeRefused):
            probes.resolve_in_scope(bad, ["10.0.0.0/8"])


def test_tcp_check_and_events(org, device, loopback_allowed, ros_server):
    AuthorisedNetwork.objects.create(organization=org, cidr="127.0.0.0/8")
    c = ServiceCheck.objects.create(organization=org, name="api port", kind="tcp", device=device, target="127.0.0.1",
                                    port=ros_server.server_address[1], failures_before_alert=2)
    assert run_check(c.pk) == "ok"
    c.refresh_from_db()
    assert c.last_ok and c.last_latency_ms is not None
    ServiceCheck.objects.filter(pk=c.pk).update(port=1)
    run_check(c.pk)
    run_check(c.pk)
    assert DeviceEvent.objects.filter(device=device, kind="check_failed").count() == 1
    ServiceCheck.objects.filter(pk=c.pk).update(port=ros_server.server_address[1])
    run_check(c.pk)
    assert DeviceEvent.objects.filter(device=device, kind="check_recovered").count() == 1
    assert CheckResult.objects.filter(service_check=c).count() == 4


def test_http_probe_pins_resolved_ip(loopback_allowed):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            H.host = self.headers["Host"]  # record before replying: the client may read it right after the response
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = probes.http_probe("127.0.0.1", "intranet.example", srv.server_address[1], "/health", False, 204, 3)
        assert r.ok and r.detail == "HTTP 204" and H.host.startswith("intranet.example")
    finally:
        srv.shutdown()


def test_check_api_validation(api):
    assert api.post("/api/service-checks/", {"name": "x", "kind": "tcp", "target": "10.0.0.1"}, format="json").status_code == 400
    assert api.post("/api/service-checks/", {"name": "x", "kind": "http", "target": "http://evil/x"}, format="json").status_code == 400
    assert api.post("/api/service-checks/", {"name": "dns", "kind": "dns", "target": "10.0.0.53", "dns_query": "example.com"}, format="json").status_code == 201


# ---- flows --------------------------------------------------------------------------------------------------
def v5_packet(records, sampling=0):
    hdr = struct.pack("!HHIIIIBBH", 5, len(records), 0, 0, 0, 1, 0, 0, sampling)
    body = b""
    for src, dst, proto, sport, dport, octets, pkts in records:
        body += struct.pack("!4s4s4sHHIIIIHHBBBBHHBBH", bytes(map(int, src.split("."))), bytes(map(int, dst.split("."))), b"\0" * 4,
                            1, 2, pkts, octets, 0, 0, sport, dport, 0, 0, proto, 0, 0, 0, 24, 24, 0)
    return hdr + body


def test_netflow_v5():
    recs = parsers.parse(v5_packet([("10.0.0.5", "8.8.8.8", 17, 5353, 53, 1200, 3)]), "1.1.1.1", parsers.TemplateCache())
    assert recs == [parsers.FlowRecord("10.0.0.5", "8.8.8.8", 17, 5353, 53, 1200, 3)]
    sampled = parsers.parse_v5(v5_packet([("10.0.0.5", "8.8.8.8", 6, 1, 443, 100, 1)], sampling=0x4000 | 100))
    assert sampled[0].bytes == 10000


def _template_v9(tid, fields):
    body = struct.pack("!HH", tid, len(fields)) + b"".join(struct.pack("!HH", f, l) for f, l in fields)
    return struct.pack("!HH", 0, 4 + len(body)) + body


FIELDS = [(8, 4), (12, 4), (4, 1), (7, 2), (11, 2), (1, 4), (2, 4)]


def _data(tid, rows):
    body = b"".join(bytes(map(int, s.split("."))) + bytes(map(int, d.split("."))) + struct.pack("!BHHII", p, sp, dp, o, k) for s, d, p, sp, dp, o, k in rows)
    pad = (-len(body)) % 4
    return struct.pack("!HH", tid, 4 + len(body) + pad) + body + b"\0" * pad


def test_netflow_v9_templates_then_data():
    cache = parsers.TemplateCache()
    hdr = struct.pack("!HHIIII", 9, 2, 0, 0, 1, 42)
    data_only = struct.pack("!HHIIII", 9, 1, 0, 0, 2, 42) + _data(300, [("10.0.0.9", "1.2.3.4", 6, 50000, 443, 9000, 7)])
    assert parsers.parse(data_only, "r1", cache) == []  # no template yet → dropped
    pkt = hdr + _template_v9(300, FIELDS) + _data(300, [("10.0.0.9", "1.2.3.4", 6, 50000, 443, 9000, 7)])
    assert parsers.parse(pkt, "r1", cache) == [parsers.FlowRecord("10.0.0.9", "1.2.3.4", 6, 50000, 443, 9000, 7)]
    assert parsers.parse(data_only, "r1", cache)[0].bytes == 9000  # template now cached


def test_ipfix_with_enterprise_field():
    cache = parsers.TemplateCache()
    fields = FIELDS + [(0x8000 | 1, 2)]
    tbody = struct.pack("!HH", 400, len(fields)) + b"".join(
        struct.pack("!HH", f, l) + (struct.pack("!I", 14988) if f & 0x8000 else b"") for f, l in fields)
    tset = struct.pack("!HH", 2, 4 + len(tbody)) + tbody
    row = bytes([10, 0, 0, 1, 9, 9, 9, 9]) + struct.pack("!BHHII", 17, 1000, 123, 76, 1) + b"\x00\x01"
    dset = struct.pack("!HH", 400, 4 + len(row)) + row
    msg = struct.pack("!HHIII", 10, 16 + len(tset) + len(dset), 0, 1, 7) + tset + dset
    assert parsers.parse(msg, "r", cache) == [parsers.FlowRecord("10.0.0.1", "9.9.9.9", 17, 1000, 123, 76, 1)]


def sflow_packet(agent="10.9.9.9", rate=512):
    eth = b"\xaa" * 6 + b"\xbb" * 6 + b"\x81\x00" + b"\x00\x0a" + b"\x08\x00"
    ip = bytes([0x45, 0, 0, 40, 0, 0, 0, 0, 64, 6, 0, 0, 192, 168, 1, 5, 93, 184, 216, 34])
    tcp_hdr = struct.pack("!HH", 44321, 443) + b"\0" * 16
    header = eth + ip + tcp_hdr
    header += b"\0" * ((-len(header)) % 4)
    rec_body = struct.pack("!IIII", 1, 1514, 4, len(eth + ip + tcp_hdr)) + header
    record = struct.pack("!II", 1, len(rec_body)) + rec_body
    sample_body = struct.pack("!IIIIIIII", 1, 3, rate, 1000, 0, 3, 4, 1) + record
    sample = struct.pack("!II", 1, len(sample_body)) + sample_body
    return struct.pack("!II", 5, 1) + bytes(map(int, agent.split("."))) + struct.pack("!IIII", 0, 1, 1000, 1) + sample


def test_sflow_raw_header_with_vlan():
    recs = parsers.parse(sflow_packet(), "x", parsers.TemplateCache())
    assert recs == [parsers.FlowRecord("192.168.1.5", "93.184.216.34", 6, 44321, 443, 1514 * 512, 512)]


def test_collector_attributes_by_exporter_and_aggregates(org, device):
    Device.objects.filter(pk=device.pk).update(flow_enabled=True, management_ip="10.9.9.9")
    state = State()
    state.refresh_exporters()
    state.handle(v5_packet([("10.0.0.5", "8.8.8.8", 17, 5353, 53, 1000, 2), ("10.0.0.6", "8.8.8.8", 6, 40000, 443, 5000, 4)]), "10.9.9.9")
    state.handle(sflow_packet(agent="10.9.9.9"), "172.30.20.1")  # NAT'd source; agent address identifies the exporter
    state.handle(v5_packet([("1.1.1.1", "2.2.2.2", 6, 1, 2, 999, 1)]), "203.0.113.50")  # unknown exporter
    assert state.stats["unknown_exporter"] == 1 and state.stats["records"] == 3
    assert state.agg.flush(before=timezone.now() + timedelta(minutes=2)) == 1
    s = FlowSummary.objects.get(device=device)
    assert s.bytes == 6000 + 1514 * 512 and s.flows == 3
    top = FlowTalker.objects.filter(device=device, kind="dst").order_by("-bytes").first()
    assert top.key == "93.184.216.34"
    assert FlowTalker.objects.filter(device=device, kind="app", key="udp/53").exists()


def test_ambiguous_exporter_is_dropped(org, other_org, device):
    Device.objects.filter(pk=device.pk).update(flow_enabled=True, management_ip="10.9.9.9")
    Device.objects.create(organization=other_org, name="theirs", management_ip="10.9.9.9", flow_enabled=True,
                          monitoring_profile=MonitoringProfile.objects.get(organization=other_org))
    state = State()
    state.refresh_exporters()
    state.handle(v5_packet([("10.0.0.5", "8.8.8.8", 17, 1, 53, 1000, 2)]), "10.9.9.9")
    assert state.stats["unknown_exporter"] == 1


def test_flow_top_api(api, org, device):
    now = timezone.now().replace(second=0, microsecond=0)
    FlowSummary.objects.create(organization=org, device=device, bucket=now, bytes=600, packets=6, flows=2)
    FlowTalker.objects.create(organization=org, device=device, bucket=now, kind="src", key="10.0.0.5", bytes=500, packets=5)
    r = api.get("/api/flows/top/?kind=src&minutes=10")
    assert r.data["top"][0]["key"] == "10.0.0.5" and r.data["totals"]["bytes"] == 600
    assert api.get("/api/flows/top/?kind=bogus").status_code == 400
