"""MikroTik RouterOS API collector (read-only).

Speaks the RouterOS API protocol through `librouteros`: TCP 8729 with TLS (API-SSL) by default, 8728 plain
only when the credential explicitly selects it. Only `print`-style reads are issued — there is no code
path here that can modify a router.

Handles RouterOS v6 and v7 differences (/system/health shape, /interface/wireless vs /interface/wifi).
"""
import hashlib
import re
import socket
import ssl
from typing import Optional

import librouteros
from django.conf import settings
from librouteros.exceptions import ConnectionClosed, FatalError, LibRouterosError, MultiTrapError, TrapError
from librouteros.query import Key

from .base import AuthenticationError, CollectorError, DeviceReading, InterfaceReading

_DURATION = re.compile(r"(\d+)(w|d|h|ms|m|s)")
_UNITS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}


def parse_duration(value) -> Optional[int]:
    """'1w2d3h4m5s' / '3d02:10:05' / '00:01:02' → seconds."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    value = str(value).strip()
    m = re.match(r"^(?:(\d+)w)?(?:(\d+)d)?(\d{1,2}):(\d{2}):(\d{2})$", value)
    if m:
        weeks, days_, h, mi, s = (int(x) if x else 0 for x in m.groups())
        return weeks * 604800 + days_ * 86400 + h * 3600 + mi * 60 + s
    total = 0.0
    matched = False
    for num, unit in _DURATION.findall(value):
        total += int(num) * _UNITS[unit]
        matched = True
    return int(total) if matched else None


def _num(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ssl_wrapper(options: dict, host: str):
    if options.get("transport", "tls") != "tls":
        return None
    verify = options.get("tls_verify", "fingerprint")
    if verify == "ca":
        ctx = ssl.create_default_context(cadata=options["ca_pem"])
        ctx.check_hostname = False  # routers are addressed by IP; the CA pin is the trust anchor
    else:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # 'fingerprint' verifies below; 'none' is an explicit opt-in
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    expected = (options.get("tls_fingerprint") or "").lower() if verify == "fingerprint" else None

    def wrap(sock: socket.socket) -> socket.socket:
        tls = ctx.wrap_socket(sock, server_hostname=None)
        if expected:
            der = tls.getpeercert(binary_form=True) or b""
            actual = hashlib.sha256(der).hexdigest()
            if actual != expected:
                tls.close()
                raise CollectorError(f"TLS certificate fingerprint mismatch for {host} (got {actual[:16]}…)")
        return tls

    return wrap


def connect(host: str, options: dict, secret: dict, timeout: Optional[float] = None):
    try:
        return librouteros.connect(
            host=host,
            username=secret["username"],
            password=secret["password"],
            port=int(options.get("port", 8729)),
            timeout=timeout or settings.ROUTEROS_TIMEOUT,
            ssl_wrapper=_ssl_wrapper(options, host),
        )
    except (TrapError, MultiTrapError) as exc:
        # RouterOS answers a bad login with a !trap ("invalid user name or password")
        raise AuthenticationError("RouterOS login failed (check username/password and the user's 'api' policy)") from exc
    except ssl.SSLError as exc:
        raise CollectorError(f"TLS handshake failed: {exc.reason or exc}") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise CollectorError("Connection to RouterOS API timed out") from exc
    except ConnectionRefusedError as exc:
        raise CollectorError("RouterOS API port refused the connection (service disabled or address-restricted?)") from exc
    except (OSError, ConnectionClosed, FatalError) as exc:
        raise CollectorError(f"RouterOS API connection failed: {exc.__class__.__name__}") from exc


def _read(api, *path, proplist=None) -> list:
    """Print a menu; returns [] if the menu/package doesn't exist on this router."""
    try:
        p = api.path(*path)
        rows = p.select(*[Key(k) for k in proplist]) if proplist else p
        return list(rows)
    except (TrapError, MultiTrapError):
        return []


def collect(api) -> DeviceReading:
    reading = DeviceReading()

    res = (_read(api, "system", "resource") or [{}])[0]
    if not res:
        raise CollectorError("RouterOS API returned no /system/resource data")
    identity = (_read(api, "system", "identity") or [{}])[0]
    board = (_read(api, "system", "routerboard") or [{}])[0]
    reading.facts.update(
        vendor="mikrotik",
        sys_name=str(identity.get("name", "")),
        model=str(board.get("model") or res.get("board-name") or ""),
        serial_number=str(board.get("serial-number", "")),
        os_version=f"RouterOS {res.get('version', '')}".strip(),
        architecture=str(res.get("architecture-name", "")),
    )
    reading.uptime_seconds = parse_duration(res.get("uptime"))

    m = reading.metrics
    if _num(res.get("cpu-load")) is not None:
        m["cpu.load_pct"] = _num(res["cpu-load"])
    total_mem, free_mem = _num(res.get("total-memory")), _num(res.get("free-memory"))
    if total_mem and free_mem is not None:
        m["mem.total_bytes"] = total_mem
        m["mem.used_bytes"] = total_mem - free_mem
        m["mem.used_pct"] = round((total_mem - free_mem) / total_mem * 100, 2)
    total_hdd, free_hdd = _num(res.get("total-hdd-space")), _num(res.get("free-hdd-space"))
    if total_hdd and free_hdd is not None:
        m["disk.used_pct"] = round((total_hdd - free_hdd) / total_hdd * 100, 2)
        m["disk.total_bytes"] = total_hdd

    _health(_read(api, "system", "health"), m)
    reading.interfaces = _interfaces(_read(api, "interface"))
    _services(api, reading)
    return reading


def _health(rows: list, metrics: dict):
    for row in rows:
        if "name" in row:  # v7: one row per sensor
            name, value = str(row.get("name", "")), _num(row.get("value"))
            if value is None:
                continue
            if name == "cpu-temperature":
                metrics["cpu.temperature_c"] = value
            elif name in ("temperature", "board-temperature1", "sfp-temperature") and "temperature.c" not in metrics:
                metrics["temperature.c"] = value
            elif name == "voltage":
                metrics["power.voltage_v"] = value
        else:  # v6: a single row of attributes
            if _num(row.get("temperature")) is not None:
                metrics["temperature.c"] = _num(row["temperature"])
            if _num(row.get("cpu-temperature")) is not None:
                metrics["cpu.temperature_c"] = _num(row["cpu-temperature"])
            if _num(row.get("voltage")) is not None:
                metrics["power.voltage_v"] = _num(row["voltage"])


def _interfaces(rows: list) -> list:
    out = []
    for row in rows:
        rid = str(row.get(".id", ""))
        out.append(
            InterfaceReading(
                name=str(row.get("name", rid)),
                if_index=int(rid[1:], 16) if rid.startswith("*") and len(rid) > 1 else None,
                description=str(row.get("comment", "")),
                if_type=str(row.get("type", "")),
                mac_address=str(row.get("mac-address", "")).lower(),
                speed_bps=None,  # /interface has no speed; link rate comes from ethernet monitor (Phase 4)
                admin_up=not bool(row.get("disabled", False)),
                oper_up=bool(row.get("running", False)),
                in_octets=row.get("rx-byte"),
                out_octets=row.get("tx-byte"),
                counter_bits=64,
                in_errors=row.get("rx-error"),
                out_errors=row.get("tx-error"),
                in_discards=row.get("rx-drop"),
                out_discards=row.get("tx-drop"),
            )
        )
    return out


def _services(api, reading: DeviceReading):
    m = reading.metrics

    ppp = _read(api, "ppp", "active")
    by_service = {}
    for s in ppp:
        svc = str(s.get("service", "other"))
        by_service[svc] = by_service.get(svc, 0) + 1
    m["ppp.active_sessions"] = float(len(ppp))
    m["ppp.pppoe_sessions"] = float(by_service.get("pppoe", 0))
    m["ppp.l2tp_sessions"] = float(by_service.get("l2tp", 0))
    m["ppp.pptp_sessions"] = float(by_service.get("pptp", 0))
    m["ppp.ovpn_sessions"] = float(by_service.get("ovpn", 0))
    reading.extra["ppp_sessions"] = [
        {
            "name": str(s.get("name", "")),
            "service": str(s.get("service", "")),
            "address": str(s.get("address", "")),
            "caller_id": str(s.get("caller-id", "")),
            "uptime_seconds": parse_duration(s.get("uptime")),
        }
        for s in ppp[:5000]
    ]

    leases = _read(api, "ip", "dhcp-server", "lease", proplist=["status"])
    m["dhcp.bound_leases"] = float(sum(1 for lease in leases if lease.get("status") == "bound"))

    regs = _read(api, "interface", "wifi", "registration-table") or _read(api, "interface", "wireless", "registration-table")
    m["wireless.clients"] = float(len(regs))
    signals = []
    for r in regs:
        raw = str(r.get("signal") or r.get("signal-strength") or "")
        match = re.match(r"^(-?\d+)", raw)
        if match:
            signals.append(int(match.group(1)))
    if signals:
        m["wireless.signal_avg_dbm"] = round(sum(signals) / len(signals), 1)

    peers = _read(api, "interface", "wireguard", "peers")
    if peers:
        recent = [p for p in peers if (parse_duration(p.get("last-handshake")) or 10**9) < 180]
        m["wireguard.peers_total"] = float(len(peers))
        m["wireguard.peers_active"] = float(len(recent))

    tracking = (_read(api, "ip", "firewall", "connection", "tracking") or [{}])[0]
    if _num(tracking.get("total-entries")) is not None:
        m["firewall.connections"] = _num(tracking["total-entries"])


def poll(host: str, options: dict, secret: dict, timeout: Optional[float] = None) -> DeviceReading:
    api = connect(host, options, secret, timeout)
    try:
        return collect(api)
    except (ConnectionClosed, FatalError, OSError) as exc:
        raise CollectorError(f"RouterOS API session failed: {exc.__class__.__name__}") from exc
    except LibRouterosError as exc:
        raise CollectorError(f"RouterOS API error: {exc}") from exc
    finally:
        try:
            api.close()
        except Exception:  # pragma: no cover
            pass
