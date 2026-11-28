"""SNMP v2c/v3 collector.

Reads standard MIBs every SNMP agent should expose (SNMPv2-MIB system group, IF-MIB ifTable/ifXTable,
HOST-RESOURCES-MIB) plus vendor MIBs where they add value (MIKROTIK-MIB health/version/serial,
CISCO-PROCESS-MIB CPU, CISCO-MEMORY-POOL-MIB).

`SnmpClient` is the only part that does network I/O; `collect()` takes any object with the same
`get`/`walk` coroutines, so the parsing logic is unit-tested without a network and integration-tested
against the snmpsim lab agent.
"""
import asyncio
import ipaddress
from typing import Optional

from django.conf import settings
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto import rfc1902
from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject

from . import fingerprint
from .base import AuthenticationError, CollectorError, DeviceReading, InterfaceReading

# ---- OIDs -----------------------------------------------------------------------------------------
SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
HR_SYSTEM_UPTIME = "1.3.6.1.2.1.25.1.1.0"

IF_TABLE = "1.3.6.1.2.1.2.2.1"
IF_X_TABLE = "1.3.6.1.2.1.31.1.1.1"
HR_PROCESSOR_LOAD = "1.3.6.1.2.1.25.3.3.1.2"
HR_STORAGE = "1.3.6.1.2.1.25.2.3.1"
HR_STORAGE_RAM = "1.3.6.1.2.1.25.2.1.2"
HR_STORAGE_FIXED_DISK = "1.3.6.1.2.1.25.2.1.4"

MTXR_TEMPERATURE = "1.3.6.1.4.1.14988.1.1.3.10.0"  # deci-°C (RouterOS v6)
MTXR_CPU_TEMPERATURE = "1.3.6.1.4.1.14988.1.1.3.11.0"  # deci-°C
MTXR_GAUGE_TABLE = "1.3.6.1.4.1.14988.1.1.3.100.1"  # RouterOS v7: .2 name, .3 value, .4 unit
MTXR_SERIAL = "1.3.6.1.4.1.14988.1.1.7.3.0"
MTXR_VERSION = "1.3.6.1.4.1.14988.1.1.4.4.0"
CISCO_CPU_5MIN = "1.3.6.1.4.1.9.9.109.1.1.1.1.8"
CISCO_MEMPOOL = "1.3.6.1.4.1.9.9.48.1.1.1"  # .5 used, .6 free
LLDP_LOC_PORT = "1.0.8802.1.1.2.1.3.7.1"  # index localPortNum: .3 portId, .4 portDesc
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"  # index timeMark.localPortNum.remIndex: .5 chassisId .7 portId .8 portDesc .9 sysName .10 sysDesc
LLDP_REM_MAN_ADDR = "1.0.8802.1.1.2.1.4.2.1"  # index ...remIndex.addrSubtype.len.addr: .3 ifSubtype
CDP_CACHE = "1.3.6.1.4.1.9.9.23.1.2.1.1"  # index ifIndex.devIndex: .4 address .6 deviceId .7 devicePort .8 platform
ARP_PHYS = "1.3.6.1.2.1.4.22.1.2"  # ipNetToMediaPhysAddress, index ifIndex.a.b.c.d

IF_TYPES = {
    1: "other", 6: "ethernet", 23: "ppp", 24: "loopback", 53: "virtual", 71: "wireless", 117: "gigabit-ethernet",
    131: "tunnel", 135: "vlan", 136: "l3-vlan", 161: "lag", 209: "bridge",
}

AUTH_PROTOCOLS = {
    "MD5": hl.usmHMACMD5AuthProtocol,
    "SHA": hl.usmHMACSHAAuthProtocol,
    "SHA224": hl.usmHMAC128SHA224AuthProtocol,
    "SHA256": hl.usmHMAC192SHA256AuthProtocol,
    "SHA384": hl.usmHMAC256SHA384AuthProtocol,
    "SHA512": hl.usmHMAC384SHA512AuthProtocol,
}
PRIV_PROTOCOLS = {
    "DES": hl.usmDESPrivProtocol,
    "3DES": hl.usm3DESEDEPrivProtocol,
    "AES": hl.usmAesCfb128Protocol,
    "AES192": hl.usmAesCfb192Protocol,
    "AES256": hl.usmAesCfb256Protocol,
}
AUTH_ERROR_HINTS = ("wrongdigest", "unknownusername", "unknownsecurityname", "decryptionerror", "authorizationerror", "unsupportedseclevel")


def to_python(value):
    """Convert a pysnmp value to a plain Python value (None for missing)."""
    if value is None or isinstance(value, (NoSuchObject, NoSuchInstance, EndOfMibView)):
        return None
    if isinstance(value, rfc1902.ObjectIdentifier):
        return str(value)
    if isinstance(value, rfc1902.OctetString) or isinstance(value, rfc1902.IpAddress):
        return bytes(value.asOctets())
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip("\x00").strip()
    return str(value)


def mac(value) -> str:
    if isinstance(value, bytes) and len(value) == 6:
        return ":".join(f"{b:02x}" for b in value)
    return ""


class SnmpClient:
    """Thin async wrapper around pysnmp's high-level API for one device."""

    def __init__(self, host: str, credential_kind: str, options: dict, secret: dict, timeout=None, retries=None):
        self.host = host
        self.port = int(options.get("port", 161))
        self.timeout = timeout if timeout is not None else settings.SNMP_TIMEOUT
        self.retries = retries if retries is not None else settings.SNMP_RETRIES
        self.max_repetitions = settings.SNMP_MAX_REPETITIONS
        self.engine = hl.SnmpEngine()
        self.context = hl.ContextData(contextName=(options.get("context") or "").encode())
        if credential_kind == "snmp_v2c":
            self.auth = hl.CommunityData(secret["community"], mpModel=1)
        elif credential_kind == "snmp_v3":
            level = options.get("security_level", "authPriv")
            kwargs = {}
            if level in ("authNoPriv", "authPriv"):
                kwargs.update(authKey=secret["auth_password"], authProtocol=AUTH_PROTOCOLS[options["auth_protocol"]])
            if level == "authPriv":
                kwargs.update(privKey=secret["priv_password"], privProtocol=PRIV_PROTOCOLS[options["priv_protocol"]])
            self.auth = hl.UsmUserData(secret["username"], **kwargs)
        else:
            raise CollectorError(f"Unsupported SNMP credential kind {credential_kind}")
        self._target = None

    async def _get_target(self):
        if self._target is None:
            cls = hl.Udp6TransportTarget if ipaddress.ip_address(self.host).version == 6 else hl.UdpTransportTarget
            self._target = await cls.create((self.host, self.port), timeout=self.timeout, retries=self.retries)
        return self._target

    @staticmethod
    def _raise_for(error_indication, error_status=None):
        if error_indication:
            msg = str(error_indication)
            kind = type(error_indication).__name__.lower()
            if any(h in kind or h in msg.replace(" ", "").lower() for h in AUTH_ERROR_HINTS):
                raise AuthenticationError(f"SNMP authentication failed: {msg}")
            raise CollectorError(f"SNMP error: {msg}")
        if error_status:
            raise CollectorError(f"SNMP error status: {error_status.prettyPrint()}")

    async def get(self, *oids) -> dict:
        target = await self._get_target()
        err_ind, err_status, _idx, var_binds = await hl.get_cmd(
            self.engine, self.auth, target, self.context,
            *[hl.ObjectType(hl.ObjectIdentity(o)) for o in oids], lookupMib=False,
        )
        self._raise_for(err_ind, err_status)
        return {str(name): to_python(val) for name, val in var_binds}

    async def walk(self, base_oid: str) -> dict:
        """Returns {suffix_after_base: value} for every OID under base_oid (GETBULK)."""
        target = await self._get_target()
        out = {}
        prefix = base_oid + "."
        async for err_ind, err_status, _idx, var_binds in hl.bulk_walk_cmd(
            self.engine, self.auth, target, self.context, 0, self.max_repetitions,
            hl.ObjectType(hl.ObjectIdentity(base_oid)), lexicographicMode=False, lookupMib=False,
        ):
            self._raise_for(err_ind, err_status)
            for name, val in var_binds:
                oid = str(name)
                if not oid.startswith(prefix):
                    return out
                v = to_python(val)
                if v is not None:
                    out[oid[len(prefix):]] = v
        return out

    def close(self):
        try:
            self.engine.close_dispatcher()
        except Exception:  # pragma: no cover - best effort cleanup
            pass


def _columns(rows: dict) -> dict:
    """{"<col>.<index>": v} → {index: {col: v}} for single-integer-index tables."""
    table = {}
    for suffix, value in rows.items():
        col, _, index = suffix.partition(".")
        if index:
            table.setdefault(index, {})[int(col)] = value
    return table


async def _safe_walk(client, oid) -> dict:
    """Optional tables: absence or an agent error must not fail the whole poll."""
    try:
        return await client.walk(oid)
    except AuthenticationError:
        raise
    except CollectorError:
        return {}


def _interfaces(if_rows: dict, ifx_rows: dict) -> list:
    if_table, ifx_table = _columns(if_rows), _columns(ifx_rows)
    readings = []
    for index in sorted(set(if_table) | set(ifx_table), key=lambda i: int(i) if i.isdigit() else 0):
        base, ext = if_table.get(index, {}), ifx_table.get(index, {})
        hc_in, hc_out = ext.get(6), ext.get(10)
        high_speed, speed = ext.get(15), base.get(5)
        if high_speed:
            speed_bps = int(high_speed) * 1_000_000
        elif speed and speed != 4294967295:
            speed_bps = int(speed)
        else:
            speed_bps = None
        readings.append(
            InterfaceReading(
                name=text(ext.get(1)) or text(base.get(2)) or f"ifIndex {index}",
                if_index=int(index) if index.isdigit() else None,
                description=text(ext.get(18)) or text(base.get(2)),
                if_type=IF_TYPES.get(base.get(3), str(base.get(3) or "")),
                mac_address=mac(base.get(6)),
                speed_bps=speed_bps,
                admin_up=None if base.get(7) is None else base.get(7) == 1,
                oper_up=None if base.get(8) is None else base.get(8) == 1,
                in_octets=hc_in if hc_in is not None else base.get(10),
                out_octets=hc_out if hc_out is not None else base.get(16),
                counter_bits=64 if hc_in is not None else 32,
                in_errors=base.get(14),
                out_errors=base.get(20),
                in_discards=base.get(13),
                out_discards=base.get(19),
            )
        )
    return readings


def _storage(rows: dict) -> dict:
    metrics = {}
    disks_used = disks_total = 0
    for entry in _columns(rows).values():
        stype, units, size, used = entry.get(2), entry.get(4) or 0, entry.get(5) or 0, entry.get(6) or 0
        if not size or not units:
            continue
        if stype == HR_STORAGE_RAM and "mem.total_bytes" not in metrics:
            metrics["mem.total_bytes"] = float(size * units)
            metrics["mem.used_bytes"] = float(used * units)
            metrics["mem.used_pct"] = round(used / size * 100, 2)
        elif stype == HR_STORAGE_FIXED_DISK:
            disks_used += used * units
            disks_total += size * units
    if disks_total:
        metrics["disk.used_pct"] = round(disks_used / disks_total * 100, 2)
        metrics["disk.total_bytes"] = float(disks_total)
    return metrics


async def collect(client) -> DeviceReading:
    scalars = await client.get(SYS_DESCR, SYS_OBJECT_ID, SYS_UPTIME, SYS_NAME, SYS_LOCATION, HR_SYSTEM_UPTIME)
    if scalars.get(SYS_OBJECT_ID) is None and scalars.get(SYS_DESCR) is None:
        raise CollectorError("Agent answered but exposes no SNMPv2-MIB system group (check view/ACL)")

    reading = DeviceReading()
    descr = text(scalars.get(SYS_DESCR))
    sys_oid = text(scalars.get(SYS_OBJECT_ID))
    reading.facts.update(sys_description=descr, sys_object_id=sys_oid, sys_name=text(scalars.get(SYS_NAME)))
    reading.facts.update(fingerprint.identify(sys_oid, descr))
    ticks = scalars.get(HR_SYSTEM_UPTIME) or scalars.get(SYS_UPTIME)
    if ticks is not None:
        reading.uptime_seconds = int(ticks) // 100

    # Sequential on purpose: one outstanding request at a time is gentler on small router CPUs.
    if_rows = await _safe_walk(client, IF_TABLE)
    ifx_rows = await _safe_walk(client, IF_X_TABLE)
    cpu_rows = await _safe_walk(client, HR_PROCESSOR_LOAD)
    storage_rows = await _safe_walk(client, HR_STORAGE)
    reading.interfaces = _interfaces(if_rows, ifx_rows)
    loads = [v for v in cpu_rows.values() if isinstance(v, int)]
    if loads:
        reading.metrics["cpu.load_pct"] = round(sum(loads) / len(loads), 2)
    reading.metrics.update(_storage(storage_rows))

    await _neighbours_and_arp(client, reading)

    vendor = reading.facts.get("vendor")
    if vendor == "mikrotik":
        await _mikrotik_extras(client, reading)
    elif vendor == "cisco":
        await _cisco_extras(client, reading)
    return reading


def _printable(value) -> str:
    """Chassis/port IDs are often MAC addresses in raw octets."""
    if isinstance(value, bytes) and len(value) == 6 and not value.isascii():
        return mac(value)
    if isinstance(value, bytes) and len(value) == 6 and any(b < 32 for b in value):
        return mac(value)
    return text(value)


async def _neighbours_and_arp(client, reading: DeviceReading):
    by_index = {str(i.if_index): i.name for i in reading.interfaces if i.if_index is not None}
    neighbours = []

    loc = _columns(await _safe_walk(client, LLDP_LOC_PORT))
    rem = await _safe_walk(client, LLDP_REM)
    if rem:
        addrs = {}
        for suffix in (await _safe_walk(client, LLDP_REM_MAN_ADDR)):
            parts = suffix.split(".")
            # col.timeMark.localPort.remIndex.subtype.len.a.b.c.d  (subtype 1 = IPv4)
            if len(parts) >= 10 and parts[4] == "1" and parts[5] == "4":
                addrs[(parts[2], parts[3])] = ".".join(parts[6:10])
        rows = {}
        for suffix, value in rem.items():
            parts = suffix.split(".")
            if len(parts) >= 4:
                rows.setdefault((parts[2], parts[3]), {})[int(parts[0])] = value
        for (port, idx), row in rows.items():
            local = loc.get(port, {})
            neighbours.append({
                "protocol": "lldp",
                "local_interface": text(local.get(4)) or text(local.get(3)) or by_index.get(port, port),
                "remote_name": text(row.get(9)),
                "remote_address": addrs.get((port, idx), ""),
                "remote_mac": _printable(row.get(5)) if isinstance(row.get(5), bytes) and len(row.get(5)) == 6 else "",
                "remote_port": _printable(row.get(7)) or text(row.get(8)),
                "remote_platform": text(row.get(10))[:128],
            })

    for index, row in _columns(await _safe_walk(client, CDP_CACHE)).items():
        if_index = index.split(".")[0]
        addr = row.get(4)
        neighbours.append({
            "protocol": "cdp",
            "local_interface": by_index.get(if_index, if_index),
            "remote_name": text(row.get(6)),
            "remote_address": ".".join(str(b) for b in addr) if isinstance(addr, bytes) and len(addr) == 4 else "",
            "remote_mac": "",
            "remote_port": text(row.get(7)),
            "remote_platform": text(row.get(8))[:128],
        })
    reading.extra["neighbors"] = neighbours

    arp = []
    for suffix, value in (await _safe_walk(client, ARP_PHYS)).items():
        parts = suffix.split(".")
        if len(parts) == 5 and mac(value):
            arp.append({"address": ".".join(parts[1:]), "mac": mac(value), "interface": by_index.get(parts[0], parts[0])})
    reading.extra["arp"] = arp[:20000]


async def _mikrotik_extras(client, reading: DeviceReading):
    try:
        mt = await client.get(MTXR_TEMPERATURE, MTXR_CPU_TEMPERATURE, MTXR_SERIAL, MTXR_VERSION)
    except AuthenticationError:
        raise
    except CollectorError:
        mt = {}
    if mt.get(MTXR_TEMPERATURE) is not None:
        reading.metrics["temperature.c"] = mt[MTXR_TEMPERATURE] / 10
    if mt.get(MTXR_CPU_TEMPERATURE) is not None:
        reading.metrics["cpu.temperature_c"] = mt[MTXR_CPU_TEMPERATURE] / 10
    if mt.get(MTXR_SERIAL):
        reading.facts["serial_number"] = text(mt[MTXR_SERIAL])
    if mt.get(MTXR_VERSION):
        reading.facts["os_version"] = f"RouterOS {text(mt[MTXR_VERSION])}"
    if "temperature.c" not in reading.metrics:
        gauges = _columns(await _safe_walk(client, MTXR_GAUGE_TABLE))
        for entry in gauges.values():
            name, value, unit = text(entry.get(2)).lower(), entry.get(3), entry.get(4)
            if value is None or unit != 1:  # 1 = celsius
                continue
            if name == "cpu-temperature":
                reading.metrics["cpu.temperature_c"] = float(value)
            elif "temperature" in name and "temperature.c" not in reading.metrics:
                reading.metrics["temperature.c"] = float(value)


async def _cisco_extras(client, reading: DeviceReading):
    if "cpu.load_pct" not in reading.metrics:
        loads = [v for v in (await _safe_walk(client, CISCO_CPU_5MIN)).values() if isinstance(v, int)]
        if loads:
            reading.metrics["cpu.load_pct"] = round(sum(loads) / len(loads), 2)
    if "mem.used_pct" not in reading.metrics:
        used = free = 0
        for entry in _columns(await _safe_walk(client, CISCO_MEMPOOL)).values():
            used += entry.get(5) or 0
            free += entry.get(6) or 0
        if used + free:
            reading.metrics["mem.used_pct"] = round(used / (used + free) * 100, 2)
            reading.metrics["mem.total_bytes"] = float(used + free)
            reading.metrics["mem.used_bytes"] = float(used)


def poll(host: str, credential_kind: str, options: dict, secret: dict, timeout: Optional[float] = None) -> DeviceReading:
    client = SnmpClient(host, credential_kind, options, secret, timeout=timeout)

    async def run():
        try:
            return await collect(client)
        finally:
            client.close()

    return asyncio.run(run())
