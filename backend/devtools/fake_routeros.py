"""RouterOS API simulator — LAB AND TEST USE ONLY.

Implements the real RouterOS API wire protocol (length-prefixed words, sentences, !re/!done/!trap) over TCP,
optionally with TLS, and serves plausible, changing data for the read-only menus the platform polls.
The platform's collector talks to it exactly as it would to a router, so this exercises the real client
code path. It is NOT a router and never pretends to be one in the UI: register it as a lab device.

    python -m devtools.fake_routeros --port 8728 --user nms --password secret
    python -m devtools.fake_routeros --port 8729 --tls --user nms --password secret
"""
import argparse
import os
import random
import socket
import socketserver
import ssl
import threading
import time


# ------------------------------------------------------------------------------- wire protocol
def encode_length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    if n < 0x10000000:
        return (n | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + n.to_bytes(4, "big")


def read_exact(sock, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("client closed")
        buf += chunk
    return buf


def read_length(sock) -> int:
    first = read_exact(sock, 1)[0]
    if first < 0x80:
        return first
    if first < 0xC0:
        return ((first & 0x3F) << 8) | read_exact(sock, 1)[0]
    if first < 0xE0:
        return ((first & 0x1F) << 16) | int.from_bytes(read_exact(sock, 2), "big")
    if first < 0xF0:
        return ((first & 0x0F) << 24) | int.from_bytes(read_exact(sock, 3), "big")
    return int.from_bytes(read_exact(sock, 4), "big")


def read_sentence(sock) -> list:
    words = []
    while True:
        n = read_length(sock)
        if n == 0:
            return words
        words.append(read_exact(sock, n).decode("utf-8", errors="replace"))


def write_sentence(sock, *words: str):
    data = b"".join(encode_length(len(w.encode())) + w.encode() for w in words) + b"\x00"
    sock.sendall(data)


def fmt_duration(seconds: int) -> str:
    out = ""
    for unit, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            out += f"{seconds // size}{unit}"
            seconds %= size
    return out + f"{seconds}s"


# ------------------------------------------------------------------------------- simulated router
class SimulatedRouter:
    def __init__(self, identity="lab-ccr", version="7.16.2 (stable)", routeros_v6=False, seed=None, uptime_offset=86400 * 3):
        self.identity = identity
        self.version = "6.49.17 (long-term)" if routeros_v6 else version
        self.v6 = routeros_v6
        self.started = time.time() - uptime_offset
        self.rng = random.Random(seed)
        # bytes/second each direction per interface
        self.interfaces = [
            {"name": "ether1-wan", "type": "ether", "rate": (12_000_000, 3_000_000), "running": True, "mac": "4C:5E:0C:11:22:01"},
            {"name": "ether2", "type": "ether", "rate": (2_000_000, 8_000_000), "running": True, "mac": "4C:5E:0C:11:22:02"},
            {"name": "ether3", "type": "ether", "rate": (0, 0), "running": False, "mac": "4C:5E:0C:11:22:03"},
            {"name": "bridge-lan", "type": "bridge", "rate": (2_000_000, 8_000_000), "running": True, "mac": "4C:5E:0C:11:22:02"},
        ]
        self.lock = threading.Lock()
        # Mutable lab state so tests/demos can change config and sessions.
        self.firewall_filter = [
            {".id": "*1", "chain": "input", "action": "accept", "connection-state": "established,related", "bytes": "0", "packets": "0"},
            {".id": "*2", "chain": "input", "action": "drop", "in-interface": "ether1-wan", "bytes": "0", "packets": "0"},
        ]
        self.firewall_nat = [{".id": "*1", "chain": "srcnat", "action": "masquerade", "out-interface": "ether1-wan", "bytes": "0"}]
        self.vpn_users = ["branch-office"]
        # Monotonic byte counters: advanced by rate × elapsed × jitter on every read, like real hardware.
        self.counters = {i["name"]: [i["rate"][0] * self.uptime(), i["rate"][1] * self.uptime()] for i in self.interfaces}
        self.counter_ts = time.time()
        self.extra_arp = []

    def reboot(self):
        with self.lock:
            self.started = time.time()
            self.counters = {}  # counters reset on reboot

    def uptime(self) -> int:
        return int(time.time() - self.started)

    def menu(self, path: str) -> list:
        up = self.uptime()
        if path == "/system/resource":
            return [{
                "uptime": fmt_duration(up), "version": self.version, "build-time": "2024-11-25 10:00:00",
                "free-memory": str(1073741824 - self.rng.randint(250, 420) * 1048576), "total-memory": "1073741824",
                "cpu": "ARM64", "cpu-count": "4", "cpu-load": str(self.rng.randint(3, 35)),
                "free-hdd-space": "98566144", "total-hdd-space": "134217728",
                "architecture-name": "arm64", "board-name": "CCR2004-16G-2S+", "platform": "MikroTik",
            }]
        if path == "/system/identity":
            return [{"name": self.identity}]
        if path == "/system/routerboard":
            return [{"routerboard": "true", "model": "CCR2004-16G-2S+", "serial-number": "HE10A1B2C3D", "current-firmware": self.version.split()[0]}]
        if path == "/system/health":
            temp = 40 + self.rng.randint(0, 8)
            if self.v6:
                return [{"voltage": "24.1", "temperature": str(temp)}]
            return [
                {".id": "*1", "name": "cpu-temperature", "value": str(temp + 9), "type": "C"},
                {".id": "*2", "name": "temperature", "value": str(temp), "type": "C"},
                {".id": "*3", "name": "voltage", "value": "24.1", "type": "V"},
            ]
        if path == "/interface":
            with self.lock:
                now = time.time()
                dt, self.counter_ts = max(0.0, now - self.counter_ts), now
                for iface in self.interfaces:
                    c = self.counters.setdefault(iface["name"], [0, 0])
                    c[0] += iface["rate"][0] * dt * self.rng.uniform(0.8, 1.2)
                    c[1] += iface["rate"][1] * dt * self.rng.uniform(0.8, 1.2)
            rows = []
            for i, iface in enumerate(self.interfaces, start=1):
                rx_rate, tx_rate = iface["rate"]
                rx_bytes, tx_bytes = self.counters[iface["name"]]
                rows.append({
                    ".id": f"*{i:X}", "name": iface["name"], "type": iface["type"], "mtu": "1500",
                    "mac-address": iface["mac"], "running": "true" if iface["running"] else "false", "disabled": "false",
                    "rx-byte": str(int(rx_bytes)), "tx-byte": str(int(tx_bytes)),
                    "rx-packet": str(int(rx_rate * up / 800)), "tx-packet": str(int(tx_rate * up / 800)),
                    "rx-error": str(up // 3600), "tx-error": "0", "rx-drop": str(up // 600), "tx-drop": "0",
                    "comment": "Upstream ISP" if iface["name"] == "ether1-wan" else "",
                })
            return rows
        if path == "/ppp/active":
            n = 40 + self.rng.randint(0, 5)
            rows = [{".id": f"*{i:X}", "name": f"customer{i:03d}", "service": "pppoe", "caller-id": f"AA:BB:CC:00:{i // 256:02X}:{i % 256:02X}",
                     "address": f"100.64.{i // 250}.{i % 250 + 2}", "uptime": fmt_duration(min(up, 3600 * (i % 48 + 1)))} for i in range(n)]
            for j, user in enumerate(self.vpn_users):
                rows.append({".id": f"*F{j:02X}", "name": user, "service": "l2tp", "address": f"10.255.0.{j + 2}", "uptime": "2d1h"})
            return rows
        if path == "/ip/dhcp-server/lease":
            return [{".id": f"*{i:X}", "address": f"192.168.88.{i + 10}", "mac-address": f"02:00:00:00:01:{i:02X}",
                     "host-name": f"host-{i}", "server": "dhcp-lan", "status": "bound" if i % 7 else "waiting"} for i in range(60)]
        if path == "/ip/arp":
            rows = [{".id": f"*{i:X}", "address": f"192.168.88.{i + 10}", "mac-address": f"02:00:00:00:01:{i:02X}", "interface": "bridge-lan"}
                    for i in range(0, 60, 7)]
            return rows + list(self.extra_arp)
        if path == "/ip/neighbor":
            return [{".id": "*1", "interface": "ether2,bridge-lan", "address": "172.31.250.10", "mac-address": "4C:5E:0C:11:22:02",
                     "identity": "lab-snmp-ccr", "platform": "MikroTik", "board": "CCR2004-16G-2S+", "interface-name": "ether2"}]
        if path == "/queue/simple":
            return [{".id": f"*{i:X}", "name": f"customer{i:03d}", "target": f"192.168.88.{i + 10}/32", "max-limit": "10M/20M",
                     "bytes": f"{int(40_000 * (i + 1) * up)}/{int(160_000 * (i + 1) * up)}", "rate": "0/0", "disabled": "false", "dynamic": "false"}
                    for i in range(5)]
        if path == "/ip/firewall/filter":
            return list(self.firewall_filter)
        if path == "/ip/firewall/nat":
            return list(self.firewall_nat)
        if path == "/ip/firewall/address-list":
            return [{".id": f"*{i}", "list": "blocked", "address": f"203.0.113.{i}"} for i in range(1, 8)]
        if path == "/ip/route":
            return [{".id": f"*{i}", "dst-address": f"10.{i}.0.0/16", "gateway": "172.31.250.1"} for i in range(1, 13)]
        if path == "/ip/address":
            return [{".id": "*1", "address": "172.31.250.11/24", "interface": "ether1-wan"}]
        if path == "/interface/wifi/registration-table":
            raise LookupError("no such command prefix")  # exercise the v6/wireless-package fallback
        if path == "/interface/wireless/registration-table":
            return [{".id": f"*{i}", "interface": "wlan1", "mac-address": f"DC:A6:32:00:00:{i:02X}",
                     "signal-strength": f"-{55 + i}dBm@HT20", "uptime": "1h2m"} for i in range(12)]
        if path == "/interface/wireguard/peers":
            return [{".id": "*1", "interface": "wg0", "public-key": "x", "comment": "roadwarrior-anna", "current-endpoint-address": "198.51.100.7", "last-handshake": "41s"},
                    {".id": "*2", "interface": "wg0", "public-key": "y", "comment": "old-laptop", "last-handshake": "2h1m"}]
        if path == "/ip/firewall/connection/tracking":
            return [{"enabled": "auto", "total-entries": str(1500 + self.rng.randint(0, 300))}]
        raise LookupError("no such command prefix")


# ------------------------------------------------------------------------------- server
class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        srv = self.server
        sock = self.request
        if srv.ssl_context is not None:
            try:
                sock = srv.ssl_context.wrap_socket(sock, server_side=True)
            except (ssl.SSLError, OSError):
                return
        logged_in = False
        try:
            while True:
                words = read_sentence(sock)
                if not words:
                    continue
                cmd, attrs = words[0], {}
                for w in words[1:]:
                    if w.startswith("="):
                        _, k, v = w.split("=", 2)
                        attrs[k] = v
                if cmd == "/login":
                    if attrs.get("name") == srv.username and attrs.get("password") == srv.password:
                        logged_in = True
                        write_sentence(sock, "!done")
                    else:
                        write_sentence(sock, "!trap", "=message=invalid user name or password (6)")
                        write_sentence(sock, "!done")
                    continue
                if cmd == "/quit":
                    write_sentence(sock, "!fatal", "=message=session terminated on request")
                    return
                if not logged_in:
                    write_sentence(sock, "!trap", "=message=not logged in")
                    write_sentence(sock, "!done")
                    continue
                if not cmd.endswith("/print"):
                    # Read-only simulator: any write command is refused, like a read-only API user would be.
                    write_sentence(sock, "!trap", "=message=not enough permissions (9)")
                    write_sentence(sock, "!done")
                    continue
                srv.commands.append(cmd)
                try:
                    rows = srv.router.menu(cmd[: -len("/print")])
                except LookupError as exc:
                    write_sentence(sock, "!trap", "=category=0", f"=message={exc}")
                    write_sentence(sock, "!done")
                    continue
                if "count-only" in attrs:
                    write_sentence(sock, "!done", f"=ret={len(rows)}")
                    continue
                proplist = attrs.get(".proplist")
                keep = set(proplist.split(",")) if proplist else None
                for row in rows:
                    items = [(k, v) for k, v in row.items() if keep is None or k in keep]
                    write_sentence(sock, "!re", *[f"={k}={v}" for k, v in items])
                write_sentence(sock, "!done")
        except (ConnectionError, OSError):
            return


class FakeRouterOSServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, username, password, router=None, ssl_context=None):
        family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        self.address_family = family
        super().__init__(address, Handler)
        self.username, self.password = username, password
        self.router = router or SimulatedRouter()
        self.ssl_context = ssl_context
        self.commands = []

    def start_background(self):
        t = threading.Thread(target=self.serve_forever, daemon=True)
        t.start()
        return t


def make_tls_context(certfile, keyfile):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile, keyfile)
    return ctx


def generate_self_signed(cert_path, key_path, common_name="fake-routeros"):
    """Writes a self-signed cert/key; returns the SHA-256 fingerprint of the DER certificate."""
    import datetime
    import hashlib

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8728)
    p.add_argument("--user", default=os.environ.get("FAKE_ROS_USER", "nms"))
    p.add_argument("--password", default=os.environ.get("FAKE_ROS_PASSWORD"))
    p.add_argument("--identity", default=os.environ.get("FAKE_ROS_IDENTITY", "lab-ccr"))
    p.add_argument("--v6", action="store_true", help="Emulate RouterOS v6 output shapes")
    p.add_argument("--tls", action="store_true", help="Serve API-SSL with a generated self-signed certificate")
    p.add_argument("--cert-dir", default="/tmp/fake-routeros")
    args = p.parse_args()
    if not args.password:
        p.error("--password or FAKE_ROS_PASSWORD is required")
    ctx = None
    if args.tls:
        os.makedirs(args.cert_dir, exist_ok=True)
        cert, key = os.path.join(args.cert_dir, "cert.pem"), os.path.join(args.cert_dir, "key.pem")
        fp = generate_self_signed(cert, key, args.identity)
        ctx = make_tls_context(cert, key)
        print(f"TLS certificate SHA-256 fingerprint: {fp}", flush=True)
    server = FakeRouterOSServer((args.host, args.port), args.user, args.password, SimulatedRouter(args.identity, routeros_v6=args.v6), ctx)
    print(f"Fake RouterOS API ({'TLS' if ctx else 'plain'}) listening on {args.host}:{args.port} as user {args.user!r}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
