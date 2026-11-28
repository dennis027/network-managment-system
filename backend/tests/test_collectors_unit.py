"""Collector parsing, counter math and health rules — no network."""
import asyncio
from types import SimpleNamespace

import pytest

from apps.monitoring import counters, status
from apps.monitoring.collectors import fingerprint, routeros, snmp
from apps.monitoring.collectors.base import CollectorError


# ---- counters ----------------------------------------------------------------------------------------
def test_rate_basic_and_bits():
    assert counters.counter_rate(1000, 3000, 10).rate == 200
    assert counters.bps(0, 125_000_000, 10, speed_bps=1_000_000_000).rate == 100_000_000


def test_32bit_wrap_is_corrected():
    prev, curr = 2**32 - 1000, 4000
    assert counters.counter_rate(prev, curr, 10, bits=32).rate == 500


def test_64bit_decrease_is_reset_not_rate():
    r = counters.counter_rate(10_000, 50, 10, bits=64)
    assert r.rate is None and r.reason == "counter-reset"


def test_rate_above_link_speed_discarded():
    r = counters.bps(0, 10**12, 10, bits=64, speed_bps=100_000_000)
    assert r.rate is None and r.reason == "exceeds-link-speed"


def test_no_baseline_and_bad_interval():
    assert counters.counter_rate(None, 5, 10).reason == "no-baseline"
    assert counters.counter_rate(1, 5, 0).reason == "non-positive-interval"


def test_utilisation():
    assert counters.utilisation(500_000_000, 1_000_000_000) == 50.0
    assert counters.utilisation(2e9, 1e9) == 100.0
    assert counters.utilisation(1e6, None) is None


# ---- status rules ------------------------------------------------------------------------------------
PROFILE = SimpleNamespace(
    down_after_failures=3, loss_warning_pct=10, latency_warning_ms=150, cpu_warning_pct=85, memory_warning_pct=90,
    disk_warning_pct=90, temperature_warning_c=70,
)


def pv(collector, failures=0, seen=True, error=""):
    return status.PollView(collector, True, failures, object() if seen else None, error)


def test_status_unknown_until_first_success():
    assert status.evaluate(PROFILE, {}, [pv("icmp", seen=False)])[0] == "unknown"


def test_status_flap_damping_down_only_after_n_failures():
    st, reasons = status.evaluate(PROFILE, {"icmp.loss_pct": 100}, [pv("icmp", failures=2)])
    assert st == "warning" and reasons == ["No ICMP reply (2/3 before DOWN)"]
    st, reasons = status.evaluate(PROFILE, {}, [pv("icmp", failures=3)])
    assert st == "down" and "3 consecutive" in reasons[0]


def test_status_warning_on_thresholds_and_failing_management_protocol():
    st, reasons = status.evaluate(PROFILE, {"cpu.load_pct": 92, "icmp.loss_pct": 0}, [pv("icmp")])
    assert st == "warning" and reasons == ["CPU 92% ≥ 85%"]
    st, reasons = status.evaluate(PROFILE, {}, [pv("icmp"), pv("snmp", failures=4, error="timeout")])
    assert st == "warning" and "SNMP not responding" in reasons[0]


def test_status_without_icmp_uses_management_protocols():
    assert status.evaluate(PROFILE, {}, [pv("snmp", failures=3), pv("routeros", failures=3)])[0] == "down"
    assert status.evaluate(PROFILE, {}, [pv("snmp", failures=3), pv("routeros")])[0] == "warning"


def test_status_paused():
    assert status.evaluate(PROFILE, {}, [pv("icmp")], monitoring_enabled=False)[0] == "paused"


# ---- fingerprinting ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "oid,descr,vendor,extra",
    [
        ("1.3.6.1.4.1.14988.1", "RouterOS RB4011iGS+", "mikrotik", {"model": "RB4011iGS+"}),
        ("1.3.6.1.4.1.9.1.1208", "Cisco IOS Software, C2960X Software, Version 15.2(7)E4, RELEASE", "cisco", {"os_version": "15.2(7)E4"}),
        ("1.3.6.1.4.1.8072.3.2.10", "Linux nms 6.8.0-138-generic #1 SMP", "linux", {"os_version": "Linux 6.8.0-138-generic"}),
        ("1.3.6.1.4.1.41112.1.6", "UAP-AC-Pro", "ubiquiti", {}),
        ("1.3.6.1.4.1.99999.1", "Something", "other", {}),
        ("", "", "unknown", {}),
    ],
)
def test_fingerprint(oid, descr, vendor, extra):
    facts = fingerprint.identify(oid, descr)
    assert facts["vendor"] == vendor
    for k, v in extra.items():
        assert facts[k] == v


# ---- SNMP parsing (fake transport) -------------------------------------------------------------------
class FakeSnmp:
    def __init__(self, scalars, tables, fail_tables=()):
        self.scalars, self.tables, self.fail_tables = scalars, tables, set(fail_tables)

    async def get(self, *oids):
        return {o: self.scalars.get(o) for o in oids}

    async def walk(self, base):
        if base in self.fail_tables:
            raise CollectorError("tooBig")
        return dict(self.tables.get(base, {}))


def cisco_agent():
    return FakeSnmp(
        {
            snmp.SYS_DESCR: b"Cisco IOS Software, C2960X Software, Version 15.2(7)E4",
            snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.9.1.1208",
            snmp.SYS_UPTIME: 123456700,
            snmp.SYS_NAME: b"access-sw-3",
        },
        {
            snmp.IF_TABLE: {
                "2.10101": b"GigabitEthernet1/0/1", "3.10101": 6, "5.10101": 1000000000, "6.10101": b"\x00\x1a\x2b\x3c\x4d\x5e",
                "7.10101": 1, "8.10101": 2, "10.10101": 5000, "16.10101": 7000, "14.10101": 3, "20.10101": 0,
                "2.10102": b"Vlan10", "3.10102": 136, "5.10102": 4294967295, "7.10102": 1, "8.10102": 1,
                "10.10102": 100, "16.10102": 200,
            },
            snmp.IF_X_TABLE: {
                "1.10101": b"Gi1/0/1", "6.10101": 2**40, "10.10101": 2**41, "15.10101": 1000, "18.10101": b"uplink to core",
                "1.10102": b"Vl10", "15.10102": 10000,
            },
            snmp.CISCO_CPU_5MIN: {"1": 12, "2": 18},
            snmp.CISCO_MEMPOOL: {"5.1": 300, "6.1": 700},
        },
        fail_tables=[snmp.HR_STORAGE],
    )


def test_snmp_collect_cisco_parsing():
    reading = asyncio.run(snmp.collect(cisco_agent()))
    assert reading.facts["vendor"] == "cisco" and reading.facts["os_version"] == "15.2(7)E4"
    assert reading.facts["sys_name"] == "access-sw-3"
    assert reading.uptime_seconds == 1234567
    gi, vl = reading.interfaces
    assert gi.name == "Gi1/0/1" and gi.description == "uplink to core" and gi.mac_address == "00:1a:2b:3c:4d:5e"
    assert gi.counter_bits == 64 and gi.in_octets == 2**40 and gi.oper_up is False and gi.speed_bps == 1_000_000_000
    assert vl.counter_bits == 32 and vl.in_octets == 100 and vl.speed_bps == 10_000_000_000 and vl.if_type == "l3-vlan"
    assert reading.metrics["cpu.load_pct"] == 15.0
    assert reading.metrics["mem.used_pct"] == 30.0  # from CISCO-MEMORY-POOL since HOST-RESOURCES failed


def test_snmp_collect_mikrotik_v7_gauge_table_temperature():
    agent = FakeSnmp(
        {snmp.SYS_DESCR: b"RouterOS hEX S", snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.14988.1", snmp.HR_SYSTEM_UPTIME: 8640000,
         snmp.MTXR_VERSION: b"7.15.3", snmp.MTXR_SERIAL: b"HCQ0123"},
        {
            snmp.HR_PROCESSOR_LOAD: {"1": 10, "2": 30},
            snmp.HR_STORAGE: {"2.65536": snmp.HR_STORAGE_RAM, "4.65536": 1024, "5.65536": 262144, "6.65536": 65536},
            snmp.MTXR_GAUGE_TABLE: {"2.1": b"cpu-temperature", "3.1": 51, "4.1": 1, "2.2": b"board-temperature1", "3.2": 44, "4.2": 1,
                                     "2.3": b"voltage", "3.3": 240, "4.3": 4},
        },
    )
    reading = asyncio.run(snmp.collect(agent))
    assert reading.facts["model"] == "hEX" or reading.facts["model"].startswith("hEX")
    assert reading.facts["os_version"] == "RouterOS 7.15.3" and reading.facts["serial_number"] == "HCQ0123"
    assert reading.uptime_seconds == 86400
    assert reading.metrics["cpu.load_pct"] == 20.0 and reading.metrics["mem.used_pct"] == 25.0
    assert reading.metrics["cpu.temperature_c"] == 51.0 and reading.metrics["temperature.c"] == 44.0


def test_snmp_collect_rejects_agent_without_system_group():
    with pytest.raises(CollectorError):
        asyncio.run(snmp.collect(FakeSnmp({}, {})))


# ---- RouterOS helpers --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value,seconds",
    [("1w2d3h4m5s", 788645), ("45s", 45), ("3d02:10:05", 267005), ("00:01:02", 62), ("150ms", 0), ("", None), (None, None), (17, 17)],
)
def test_parse_duration(value, seconds):
    assert routeros.parse_duration(value) == seconds


def test_routeros_health_v6_and_v7_shapes():
    m6, m7 = {}, {}
    routeros._health([{"temperature": 41, "voltage": "24.2"}], m6)
    routeros._health([{"name": "cpu-temperature", "value": 55}, {"name": "temperature", "value": 40}], m7)
    assert m6 == {"temperature.c": 41.0, "power.voltage_v": 24.2}
    assert m7 == {"cpu.temperature_c": 55.0, "temperature.c": 40.0}
