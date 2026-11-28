"""Real SNMP over UDP against an snmpsim agent serving lab/snmpsim/data (MikroTik-style MIB).

Exercises pysnmp, the collector and the whole poll task with no mocks. Skips if snmpsim isn't installed.
"""
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from apps.devices.models import CredentialProfile, Device, Interface, MonitoringProfile
from apps.devices.services import sync_poll_states
from apps.monitoring import tasks
from apps.monitoring.collectors import snmp
from apps.monitoring.models import MetricSample
from apps.organizations.models import AuthorisedNetwork

pytestmark = pytest.mark.lab
DATA_DIR = Path(__file__).resolve().parents[2] / "lab" / "snmpsim" / "data"


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def snmp_agent():
    exe = shutil.which("snmpsim-command-responder") or str(Path(sys.executable).parent / "snmpsim-command-responder")
    if not Path(exe).exists() or not DATA_DIR.exists():
        pytest.skip("snmpsim not installed (pip install -r requirements-dev.txt)")
    port = _free_udp_port()
    proc = subprocess.Popen(
        [exe, f"--data-dir={DATA_DIR}", f"--agent-udpv4-endpoint=127.0.0.1:{port}", f"--cache-dir={tempfile.mkdtemp()}",
         "--v3-user=nmslab", "--v3-auth-key=labauthpass1", "--v3-auth-proto=SHA256", "--v3-priv-key=labprivpass1", "--v3-priv-proto=AES"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            snmp.poll("127.0.0.1", "snmp_v2c", {"port": port}, {"community": "mikrotik-lab"}, timeout=0.5)
            break
        except Exception:
            time.sleep(0.3)
    else:
        proc.kill()
        pytest.skip("snmpsim did not start")
    yield port
    proc.terminate()
    proc.wait(5)


def test_snmp_v3_authpriv_against_agent(snmp_agent):
    opts = {"port": snmp_agent, "security_level": "authPriv", "auth_protocol": "SHA256", "priv_protocol": "AES", "context": "mikrotik-lab"}
    r = snmp.poll("127.0.0.1", "snmp_v3", opts, {"username": "nmslab", "auth_password": "labauthpass1", "priv_password": "labprivpass1"})
    assert r.facts["vendor"] == "mikrotik" and r.facts["sys_name"] == "lab-snmp-ccr"
    from apps.monitoring.collectors.base import AuthenticationError

    with pytest.raises(AuthenticationError):
        snmp.poll("127.0.0.1", "snmp_v3", opts, {"username": "nmslab", "auth_password": "WRONGpass12", "priv_password": "labprivpass1"}, timeout=1)


@pytest.mark.django_db
def test_snmp_poll_task_end_to_end(snmp_agent, org, loopback_allowed):
    AuthorisedNetwork.objects.create(organization=org, cidr="127.0.0.0/8")
    cred = CredentialProfile.objects.create(organization=org, name="lab", kind="snmp_v2c", options={"port": snmp_agent}, secret={"community": "mikrotik-lab"})
    d = Device.objects.create(organization=org, name="lab-snmp", management_ip="127.0.0.1", snmp_credential=cred,
                              monitoring_profile=MonitoringProfile.objects.get(organization=org))
    sync_poll_states(d)
    assert tasks.poll_snmp(str(d.pk)) == "ok"
    time.sleep(2.2)
    assert tasks.poll_snmp(str(d.pk)) == "ok"
    d.refresh_from_db()
    assert d.vendor == "mikrotik" and d.os_version == "RouterOS 7.16.2" and d.serial_number == "HE10SNMP001"
    assert d.latest["temperature.c"] == 44.0 and 0 <= d.latest["cpu.load_pct"] <= 100
    wan = Interface.objects.get(device=d, name="ether1-wan")
    # snmpsim grows ifHCInOctets at 9,000,000 B/s → 72 Mbit/s
    assert wan.in_bps == pytest.approx(72_000_000, rel=0.05)
    assert wan.counter_bits == 64 and wan.speed_bps == 1_000_000_000 and wan.description == "Upstream ISP"
    assert Interface.objects.get(device=d, name="ether3").oper_up is False
    assert MetricSample.objects.filter(device=d, name="if.in_bps", ts__gte=timezone.now() - timedelta(minutes=1)).exists()
