"""Read-only configuration export over SSH.

Only a fixed, vendor-specific *show/export* command is ever executed (never user input). The server host
key is verified before authentication: against the credential's pinned SHA-256 if set, otherwise
trust-on-first-use pinned per device (a later mismatch is refused and raised as a security event).
"""
import hashlib
import io
import re
import socket

import paramiko

from apps.monitoring.collectors.base import AuthenticationError, CollectorError

MAX_OUTPUT = 5 * 1024 * 1024
EXPORT_COMMANDS = {
    "mikrotik": "/export",  # v7 hides sensitive values by default; v6 needs hide-sensitive (see command_for)
    "cisco": "show running-config",
    "juniper": "show configuration | display set | no-more",
    "arista": "show running-config",
    "huawei": "display current-configuration",
    "fortinet": "show full-configuration",
}
# Lines that change on every export and would otherwise look like a config change.
VOLATILE = [
    re.compile(r"^#\s*\w{3}/\d{2}/\d{4} \d{2}:\d{2}:\d{2} by RouterOS.*$"),  # v6 header
    re.compile(r"^#\s*\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} by RouterOS.*$"),  # v7 header
    re.compile(r"^! Last configuration change at .*$"),
    re.compile(r"^! NVRAM config last updated at .*$"),
    re.compile(r"^Current configuration : \d+ bytes$"),
    re.compile(r"^## Last commit: .*$"),
]


class HostKeyMismatch(CollectorError):
    def __init__(self, expected, actual):
        super().__init__(f"SSH host key mismatch (expected {expected[:16]}…, got {actual[:16]}…). Refusing to authenticate.")
        self.expected, self.actual = expected, actual


def command_for(vendor: str, os_version: str = "") -> str:
    if vendor == "mikrotik" and os_version.startswith("RouterOS 6"):
        return "/export hide-sensitive"
    cmd = EXPORT_COMMANDS.get(vendor)
    if not cmd:
        raise CollectorError(f"Configuration export is not supported for vendor '{vendor}'")
    return cmd


def normalise(text: str) -> str:
    lines = [l.rstrip() for l in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(l for l in lines if not any(p.match(l) for p in VOLATILE)).strip() + "\n"


def _load_key(secret):
    pem = secret.get("private_key")
    if not pem:
        return None
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(pem), password=secret.get("key_passphrase") or None)
        except (paramiko.SSHException, ValueError):
            continue
    raise CollectorError("Unsupported or encrypted private key")


def fetch(host, port, secret, command, expected_host_key="", timeout=15.0):
    """Returns (output, host_key_sha256)."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise CollectorError(f"SSH connection failed: {exc.__class__.__name__}") from exc
    transport = paramiko.Transport(sock)
    transport.banner_timeout = timeout
    transport.auth_timeout = timeout
    try:
        transport.start_client(timeout=timeout)
        key = transport.get_remote_server_key()
        fingerprint = hashlib.sha256(key.asbytes()).hexdigest()
        if expected_host_key and expected_host_key != fingerprint:
            raise HostKeyMismatch(expected_host_key, fingerprint)
        pkey = _load_key(secret)
        try:
            if pkey is not None:
                transport.auth_publickey(secret["username"], pkey)
            else:
                transport.auth_password(secret["username"], secret["password"])
        except paramiko.AuthenticationException as exc:
            raise AuthenticationError("SSH authentication failed") from exc
        chan = transport.open_session(timeout=timeout)
        chan.settimeout(timeout)
        chan.exec_command(command)
        buf = bytearray()
        while True:
            chunk = chan.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > MAX_OUTPUT:
                raise CollectorError("Configuration output exceeds 5 MB")
        status = chan.recv_exit_status()
        if status not in (0, -1) and not buf:
            raise CollectorError(f"Export command exited with status {status}")
        return buf.decode("utf-8", errors="replace"), fingerprint
    except (paramiko.SSHException, socket.timeout, EOFError, OSError) as exc:
        raise CollectorError(f"SSH session failed: {exc.__class__.__name__}: {exc}"[:200]) from exc
    finally:
        transport.close()
