"""Service probes. Every probe connects to an IP that has already passed the scope check, so a hostname
cannot be re-resolved to an internal address between validation and connection (DNS rebinding)."""
import http.client
import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import dns.exception
import dns.message
import dns.query
import dns.rdatatype

from apps.core import netscope


@dataclass
class ProbeResult:
    ok: bool
    latency_ms: Optional[float] = None
    detail: str = ""
    tls_days_left: Optional[int] = None


class ScopeRefused(Exception):
    pass


def resolve_in_scope(target: str, authorised_cidrs) -> str:
    """Return one IP for target that is allowed: inside the org's authorised networks, or a public
    (globally routable) address. Private/internal addresses outside the authorised networks are refused."""
    try:
        candidates = [str(ipaddress.ip_address(target))]
    except ValueError:
        try:
            infos = socket.getaddrinfo(target, None, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise ScopeRefused(f"Cannot resolve {target}: {exc}") from exc
        candidates = list(dict.fromkeys(i[4][0] for i in infos))
    for ip in candidates:
        addr = ipaddress.ip_address(ip)
        if netscope.is_denied_ip(addr):
            continue
        try:
            netscope.assert_ip_in_scope(ip, authorised_cidrs)
            return ip
        except netscope.ScopeError:
            if addr.is_global:
                return ip
    raise ScopeRefused(f"{target} resolves only to addresses this organisation may not probe")


def tcp(ip, port, timeout) -> ProbeResult:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return ProbeResult(True, round((time.perf_counter() - t0) * 1000, 2), f"connected to {ip}:{port}")
    except OSError as exc:
        return ProbeResult(False, None, f"{exc.__class__.__name__}: {exc}"[:200])


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, ip, host, port, timeout, context):
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, ip, host, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


def http_probe(ip, host, port, path, use_tls, expected_status, timeout) -> ProbeResult:
    t0 = time.perf_counter()
    days_left = None
    try:
        if use_tls:
            ctx = ssl.create_default_context()
            conn = _PinnedHTTPS(ip, host, port, timeout, ctx)
        else:
            conn = _PinnedHTTP(ip, host, port, timeout)
        conn.request("GET", path or "/", headers={"User-Agent": "DEN-NMS-check/1.0", "Connection": "close"})
        resp = conn.getresponse()
        resp.read(65536)
        latency = round((time.perf_counter() - t0) * 1000, 2)
        if use_tls:
            cert = conn.sock.getpeercert()
            if cert and cert.get("notAfter"):
                expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), tz=timezone.utc)
                days_left = (expires - datetime.now(timezone.utc)).days
        conn.close()
        ok = resp.status == expected_status if expected_status else resp.status < 400
        return ProbeResult(ok, latency, f"HTTP {resp.status}", days_left)
    except ssl.SSLCertVerificationError as exc:
        return ProbeResult(False, None, f"TLS verification failed: {exc.verify_message}"[:200])
    except (OSError, http.client.HTTPException) as exc:
        return ProbeResult(False, None, f"{exc.__class__.__name__}: {exc}"[:200])


def dns_probe(server_ip, name, timeout) -> ProbeResult:
    q = dns.message.make_query(name, dns.rdatatype.A)
    t0 = time.perf_counter()
    try:
        r = dns.query.udp(q, server_ip, timeout=timeout)
    except (dns.exception.DNSException, OSError) as exc:
        return ProbeResult(False, None, f"{exc.__class__.__name__}"[:200])
    latency = round((time.perf_counter() - t0) * 1000, 2)
    answers = [rr.to_text() for rrset in r.answer for rr in rrset]
    if r.rcode() != 0 or not answers:
        return ProbeResult(False, latency, f"rcode {dns.rcode.to_text(r.rcode())}, {len(answers)} answers")
    return ProbeResult(True, latency, f"{name} → {', '.join(answers[:3])}")
