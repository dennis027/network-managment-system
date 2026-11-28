"""Outbound HTTP for notifications (webhooks, Telegram, SMS gateways).

Tenant-supplied URLs are an SSRF vector, so every request:
  * requires https (http only when OUTBOUND_ALLOW_HTTP, e.g. for lab webhooks),
  * resolves the host once and refuses non-global addresses (private, loopback, link-local, metadata,
    platform deny-list) unless the address is in OUTBOUND_ALLOW_CIDRS,
  * connects to exactly that vetted IP (no re-resolution → no DNS rebinding), with SNI/Host preserved,
  * never follows redirects and caps the response size.
"""
import http.client
import ipaddress
import json as jsonlib
import socket
import ssl
from urllib.parse import urlencode, urlsplit

from django.conf import settings

from apps.core import netscope


class OutboundError(Exception):
    pass


def _vet(host: str) -> str:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise OutboundError(f"Cannot resolve {host}") from exc
    allow = [ipaddress.ip_network(c) for c in getattr(settings, "OUTBOUND_ALLOW_CIDRS", [])]
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if any(ip in n for n in allow if n.version == ip.version):
            return str(ip)
        if ip.is_global and not netscope.is_denied_ip(ip):
            return str(ip)
    raise OutboundError(f"{host} resolves to a non-public address; refusing to connect")


def validate_url(url: str) -> None:
    parts = urlsplit(url)
    allowed = {"https"} | ({"http"} if getattr(settings, "OUTBOUND_ALLOW_HTTP", False) else set())
    if parts.scheme not in allowed:
        raise OutboundError("URL must use https")
    if not parts.hostname or parts.username or parts.password:
        raise OutboundError("URL must have a host and no embedded credentials")


def post(url: str, *, json=None, form=None, headers=None, auth=None, timeout=10.0, body=None) -> tuple:
    """Returns (status, text). Raises OutboundError on network/SSRF errors."""
    validate_url(url)
    parts = urlsplit(url)
    ip = _vet(parts.hostname)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    hdrs = {"User-Agent": "DEN-NMS/1.0", "Connection": "close", **(headers or {})}
    if body is None:
        if json is not None:
            body = jsonlib.dumps(json, default=str).encode()
            hdrs.setdefault("Content-Type", "application/json")
        elif form is not None:
            body = urlencode(form).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = b""
    if auth:
        import base64

        hdrs["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    try:
        sock = socket.create_connection((ip, port), timeout=timeout)
        if parts.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname)
        conn = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
        conn.sock = sock
        conn.request("POST", path, body=body, headers=hdrs)
        resp = conn.getresponse()
        text = resp.read(65536).decode("utf-8", errors="replace")
        conn.close()
        return resp.status, text
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise OutboundError(f"{exc.__class__.__name__}: {exc}"[:200]) from exc
