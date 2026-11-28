"""SSH server simulator for configuration-backup tests and the lab — LAB AND TEST USE ONLY.

Accepts one username/password, answers the fixed export commands with a configurable config text, and
rejects every other command (like a router with a read-only user).

    python -m devtools.fake_ssh --port 2222 --user nms --password secret
"""
import argparse
import os
import socket
import threading

import paramiko

DEFAULT_CONFIG = """# 2024-11-25 10:00:00 by RouterOS 7.16.2
# software id = ABCD-1234
/interface bridge
add name=bridge-lan
/ip address
add address=192.168.88.1/24 interface=bridge-lan network=192.168.88.0
/ip firewall filter
add action=accept chain=input connection-state=established,related
add action=drop chain=input in-interface=ether1-wan
/system identity
set name=lab-ccr-api
"""
ALLOWED = {"/export", "/export hide-sensitive", "show running-config"}


class _Server(paramiko.ServerInterface):
    def __init__(self, owner):
        self.owner = owner
        self.command = None
        self.event = threading.Event()

    def check_auth_password(self, username, password):
        ok = username == self.owner.username and password == self.owner.password
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        self.command = command.decode()
        self.event.set()
        return True


class FakeSSHServer:
    def __init__(self, host="127.0.0.1", port=0, username="nms", password="pw", config_text=DEFAULT_CONFIG, host_key=None):
        self.username, self.password, self.config_text = username, password, config_text
        self.host_key = host_key if host_key is not None else paramiko.Ed25519Key.from_private_key_file(_ephemeral_key())
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.commands = []
        self._stop = False

    def fingerprint(self):
        import hashlib

        return hashlib.sha256(self.host_key.asbytes()).hexdigest()

    def _serve_one(self, client):
        t = paramiko.Transport(client)
        t.add_server_key(self.host_key)
        srv = _Server(self)
        try:
            t.start_server(server=srv)
            chan = t.accept(10)
            if chan is None:
                return
            srv.event.wait(10)
            self.commands.append(srv.command)
            if srv.command in ALLOWED:
                chan.sendall(self.config_text.encode())
                chan.send_exit_status(0)
            else:
                chan.sendall_stderr(b"bad command name\n")
                chan.send_exit_status(1)
            chan.close()
        except (paramiko.SSHException, EOFError, OSError):
            pass
        finally:
            t.close()

    def serve_forever(self):
        while not self._stop:
            try:
                client, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve_one, args=(client,), daemon=True).start()

    def start_background(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def shutdown(self):
        self._stop = True
        self.sock.close()


def _ephemeral_key():
    import tempfile

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    path = os.path.join(tempfile.mkdtemp(), "host_ed25519")
    pem = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption())
    with open(path, "wb") as f:
        f.write(pem)
    return path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=2222)
    p.add_argument("--user", default=os.environ.get("FAKE_SSH_USER", "nms"))
    p.add_argument("--password", default=os.environ.get("FAKE_SSH_PASSWORD"))
    a = p.parse_args()
    if not a.password:
        p.error("--password or FAKE_SSH_PASSWORD is required")
    s = FakeSSHServer(a.host, a.port, a.user, a.password)
    print(f"Fake SSH (lab) on {a.host}:{s.port}, host key sha256 {s.fingerprint()}", flush=True)
    s.serve_forever()


if __name__ == "__main__":
    main()
