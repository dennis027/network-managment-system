"""Fill a separate demo organisation with realistic SAMPLE data, for demos and UI work.

    python manage.py seed_demo --email you@example.com            # create "Demo ISP (sample data)"
    python manage.py seed_demo --email you@example.com --reset    # delete it and seed again

The user (who must already exist) becomes owner of the demo organisation and can switch to it in the
dashboard; their own organisation is not touched. Everything here is invented:
  * devices use RFC 5737 documentation addresses (198.51.100.0/24, 203.0.113.0/24, never routed),
    are tagged "demo", and get no poll schedules, so the pollers never contact them;
  * 14 days of metrics: raw samples for the last 48 h plus hourly rollups derived from the same
    series, so the hourly rollup job (which rebuilds buckets from raw samples) stays consistent.
Editing a demo device in the UI re-creates its poll schedules; it will then go DOWN (unreachable).
"""
import hashlib
import math
import random
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.core.fields import EncryptedJSONField
from apps.alerts.models import AlertRule, Incident, IncidentActivity, NotificationChannel
from apps.devices.models import Device, DeviceEvent, DeviceGroup, Interface, MonitoringProfile, Site
from apps.monitoring.models import MetricRollup, MetricSample
from apps.network.models import DhcpLease, KnownMac, ManualLink, Neighbor, PPPSession, RouterState, WirelessClient
from apps.organizations.models import AuthorisedNetwork, Membership, Organization, Role

ORG_NAME = "Demo ISP (sample data)"
DEMO_TAG = "demo"
RAW_HOURS = 48
HISTORY_DAYS = 14
STEP = timedelta(minutes=10)
G = 1_000_000_000

SITES = [
    ("Nairobi CBD POP", "Kenyatta Avenue, Nairobi", -1.286389, 36.817223),
    ("Westlands POP", "Westlands, Nairobi", -1.267600, 36.810800),
    ("Mombasa POP", "Nyali, Mombasa", -4.043500, 39.668200),
    ("Kisumu POP", "Milimani, Kisumu", -0.091700, 34.768000),
]
GROUPS = ["Core", "Distribution", "Access", "Services"]

# name, ip, type, vendor, model, os, site, group, status, cpu base, extra series, interfaces [(name, speed, uplink)]
DEVICES = [
    ("core-nbo-ccr1", "198.51.100.1", "router", "mikrotik", "CCR2116-12G-4S+", "RouterOS 7.16.2", 0, 0, "up", 22,
     {}, [("sfp-sfpplus1", 10 * G, True), ("sfp-sfpplus2", 10 * G, False), ("ether1", 1 * G, False)]),
    ("core-nbo-ccr2", "198.51.100.2", "router", "mikrotik", "CCR2004-16G-2S+", "RouterOS 7.16.2", 0, 0, "up", 18,
     {}, [("sfp-sfpplus1", 10 * G, True), ("sfp-sfpplus2", 10 * G, False), ("ether1", 1 * G, False)]),
    ("bng-nbo-01", "198.51.100.3", "router", "mikrotik", "CCR1036-8G-2S+", "RouterOS 7.15.3", 0, 0, "warning", 70,
     {"ppp.active_sessions": 420}, [("sfp-sfpplus1", 10 * G, False), ("ether2-pppoe", 1 * G, False)]),
    ("fw-nbo-01", "198.51.100.4", "firewall", "fortinet", "FortiGate 100F", "FortiOS 7.4.4", 0, 0, "up", 25,
     {}, [("wan1", 1 * G, False), ("internal1", 1 * G, False)]),
    ("vpn-nbo-chr", "198.51.100.5", "vpn_gateway", "mikrotik", "CHR (x86)", "RouterOS 7.16.2", 0, 3, "up", 15,
     {"ppp.active_sessions": 18}, [("ether1", 1 * G, False)]),
    ("srv-nbo-radius", "198.51.100.6", "server", "linux", "Dell PowerEdge R250", "Ubuntu 24.04 LTS", 0, 3, "up", 12,
     {}, [("eno1", 1 * G, False)]),
    ("dist-wsl-crs1", "198.51.100.20", "switch", "mikrotik", "CRS326-24G-2S+", "RouterOS 7.16.2", 1, 1, "up", 9,
     {}, [("sfp-sfpplus1", 10 * G, False), ("ether1", 1 * G, False), ("ether2", 1 * G, False)]),
    ("ap-wsl-sector1", "198.51.100.21", "access_point", "mikrotik", "mANTBox 52 15s", "RouterOS 7.16.2", 1, 2, "up", 30,
     {"wireless.clients": 34}, [("ether1", 1 * G, False), ("wlan1", 300_000_000, False)]),
    ("ap-wsl-sector2", "198.51.100.22", "access_point", "ubiquiti", "airMAX LiteAP AC", "airOS 8.7.11", 1, 2, "warning", 35,
     {"wireless.clients": 27}, [("ath0", 450_000_000, False), ("eth0", 1 * G, False)]),
    ("dist-msa-crs1", "203.0.113.10", "switch", "mikrotik", "CRS317-1G-16S+", "RouterOS 7.16.2", 2, 1, "up", 11,
     {}, [("sfp-sfpplus1", 10 * G, False), ("sfp-sfpplus2", 10 * G, False)]),
    ("edge-msa-rb1", "203.0.113.11", "router", "mikrotik", "RB5009UG+S+IN", "RouterOS 7.16.2", 2, 2, "up", 28,
     {}, [("ether1", 1 * G, True), ("ether2", 1 * G, False), ("sfp-sfpplus1", 10 * G, False)]),
    ("edge-ksm-rb1", "203.0.113.20", "router", "mikrotik", "RB4011iGS+", "RouterOS 7.14.3", 3, 2, "down", 24,
     {}, [("ether1", 1 * G, True), ("ether2", 1 * G, False)]),
]
LINKS = [  # (a, a_if, b, b_if)
    ("core-nbo-ccr1", "sfp-sfpplus2", "core-nbo-ccr2", "sfp-sfpplus2"),
    ("core-nbo-ccr1", "ether1", "bng-nbo-01", "sfp-sfpplus1"),
    ("core-nbo-ccr2", "ether1", "dist-wsl-crs1", "sfp-sfpplus1"),
    ("dist-wsl-crs1", "ether1", "ap-wsl-sector1", "ether1"),
    ("dist-wsl-crs1", "ether2", "ap-wsl-sector2", "eth0"),
    ("core-nbo-ccr1", "sfp-sfpplus1", "dist-msa-crs1", "sfp-sfpplus1"),
    ("dist-msa-crs1", "sfp-sfpplus2", "edge-msa-rb1", "sfp-sfpplus1"),
    ("core-nbo-ccr2", "sfp-sfpplus1", "edge-ksm-rb1", "ether1"),
]
FIRST_NAMES = ["amina", "brian", "cynthia", "daniel", "esther", "felix", "grace", "hassan", "irene", "james",
               "kevin", "lucy", "mercy", "nelson", "otieno", "purity", "quincy", "ruth", "samuel", "tabitha"]


def rng_for(*parts):
    return random.Random(int(hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()[:12], 16))


def mac(r):
    return "02:" + ":".join(f"{r.randrange(256):02X}" for _ in range(5))  # locally administered


def diurnal(ts):
    """0..1, quiet around 04:00 EAT, busiest around 21:00 EAT (UTC+3)."""
    hour = (ts.hour + 3 + ts.minute / 60) % 24
    return 0.5 + 0.5 * math.cos((hour - 21) / 24 * 2 * math.pi)


class Command(BaseCommand):
    help = "Create a demo organisation with sample devices, metrics, events and incidents (SAMPLE DATA)"

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True, help="Existing user who becomes owner of the demo organisation")
        parser.add_argument("--reset", action="store_true", help="Delete an existing demo organisation first")

    def handle(self, *args, email, reset, **opts):
        User = get_user_model()
        # Never load encrypted columns (e.g. mfa_secret): the seed may run with different keys than the server.
        encrypted = [f.name for f in User._meta.concrete_fields if isinstance(f, EncryptedJSONField)]
        user = User.objects.defer(*encrypted).filter(email=email.lower()).first()
        if user is None:
            raise CommandError("No user with that email. Register in the dashboard first.")
        existing = Organization.objects.filter(name=ORG_NAME, memberships__user=user).first()
        if existing and not reset:
            raise CommandError(f"'{ORG_NAME}' already exists for this user; use --reset to recreate it")
        if existing:
            self.delete_org(existing)
            self.stdout.write(f"deleted previous '{ORG_NAME}'")
        self.now = timezone.now().replace(second=0, microsecond=0)
        with transaction.atomic():
            org = self.seed_structure(user)
        self.seed_metrics(org)  # large; batched outside the structure transaction
        self.stdout.write(self.style.SUCCESS(
            f"'{ORG_NAME}' ready with {len(DEVICES)} devices. Switch to it in the dashboard. Everything in it is sample data."))

    # ---- organisation, inventory, events, alerts, network tables -----------------------------------
    def seed_structure(self, user):
        now = self.now
        org = Organization.objects.create(name=ORG_NAME, kind=Organization.Kind.ISP, plan="msp")
        Membership.objects.create(organization=org, user=user, role=Role.OWNER)
        profile = MonitoringProfile.create_default(org)
        for cidr in ("198.51.100.0/24", "203.0.113.0/24"):
            AuthorisedNetwork.objects.create(organization=org, cidr=cidr, attested_by=user, allow_discovery=False,
                                             description="Demo data: RFC 5737 documentation range, never routed")
        sites = [Site.objects.create(organization=org, name=n, address=a, latitude=lat, longitude=lon, notes="Sample data")
                 for n, a, lat, lon in SITES]
        groups = [DeviceGroup.objects.create(organization=org, name=n, description="Sample data") for n in GROUPS]

        self.devices, self.ifaces = {}, {}
        for (name, ip, dtype, vendor, model, os_v, site_i, group_i, status, cpu, extra, ifs) in DEVICES:
            r = rng_for(name)
            boot = now - timedelta(days=r.randint(3, 90), hours=r.randint(0, 23))
            if name == "edge-msa-rb1":
                boot = now - timedelta(days=2, hours=5)  # matches the reboot event below
            down_at = now - timedelta(hours=3, minutes=12) if status == "down" else None
            latest = {
                "cpu.load_pct": round(cpu + (21 if status == "warning" and name == "bng-nbo-01" else r.uniform(-4, 4)), 1),
                "mem.used_pct": round(r.uniform(30, 68), 1),
                "icmp.rtt_avg_ms": round(r.uniform(1.5, 9) if site_i < 2 else r.uniform(14, 32), 2),
                "icmp.loss_pct": 0.0, "icmp.available": 1,
            }
            if vendor == "mikrotik":
                latest["cpu.temperature_c"] = round(r.uniform(41, 58), 1)
            latest.update({k: v for k, v in extra.items()})
            reasons = []
            if name == "bng-nbo-01":
                reasons = [f"CPU {latest['cpu.load_pct']}% ≥ {profile.cpu_warning_pct:g}%"]
            if name == "ap-wsl-sector2":
                latest["icmp.loss_pct"] = 12.0
                reasons = [f"Packet loss 12% ≥ {profile.loss_warning_pct:g}%"]
            if status == "down":
                latest.update({"icmp.loss_pct": 100.0, "icmp.available": 0})
                reasons = ["No ICMP reply for 3 consecutive polls"]
            latest["updated_at"] = (down_at or now).isoformat()
            device = Device.objects.create(
                organization=org, name=name, management_ip=ip, hostname=f"{name}.demo.invalid", device_type=dtype,
                vendor=vendor, model=model, os_version=os_v, serial_number=f"DEMO{r.randrange(10**8):08d}",
                mac_address=mac(r), sys_name=name, sys_description=f"{model} {os_v} (sample data)",
                site=sites[site_i], tags=[DEMO_TAG], metadata={"demo": True}, monitoring_profile=profile,
                status=status, status_reasons=reasons, status_changed_at=down_at or now - timedelta(hours=r.randint(2, 40)),
                last_seen_at=down_at or now, uptime_seconds=None if down_at else int((now - boot).total_seconds()),
                last_boot_at=boot, latest=latest,
            )
            device.groups.add(groups[group_i])
            self.devices[name] = (device, cpu, extra, down_at, site_i)
            for idx, (if_name, speed, uplink) in enumerate(ifs, start=1):
                self.ifaces[(name, if_name)] = Interface.objects.create(
                    organization=org, device=device, name=if_name, if_index=idx, if_type="ethernetCsmacd",
                    description="uplink to transit" if uplink else "", mac_address=mac(r), speed_bps=speed,
                    admin_up=True, oper_up=down_at is None, is_uplink=uplink,
                    last_change_at=down_at or boot,
                )

        # topology: MNDP/LLDP neighbours both ways plus one manual link
        for a, a_if, b, b_if in LINKS:
            da, db = self.devices[a][0], self.devices[b][0]
            for src, s_if, dst, d_if in ((da, a_if, db, b_if), (db, b_if, da, a_if)):
                proto = Neighbor.Protocol.MNDP if src.vendor == dst.vendor == "mikrotik" else Neighbor.Protocol.LLDP
                Neighbor.objects.create(organization=org, device=src, local_interface=s_if, protocol=proto,
                                        remote_name=dst.name, remote_address=dst.management_ip, remote_mac=dst.mac_address,
                                        remote_port=d_if, remote_platform=dst.model, remote_device=dst,
                                        last_seen=self.devices[dst.name][3] or now)
        ManualLink.objects.create(organization=org, a_device=self.devices["fw-nbo-01"][0], a_interface="internal1",
                                  b_device=self.devices["core-nbo-ccr1"][0], b_interface="ether1", label="Firewall handoff")

        self.seed_network_tables(org)
        self.seed_events_and_alerts(org, user)
        return org

    def seed_network_tables(self, org):
        now = self.now
        bng = self.devices["bng-nbo-01"][0]
        r = rng_for("ppp")
        for i in range(60):
            active = i < 48
            start = now - timedelta(hours=r.uniform(0.2, 200))
            PPPSession.objects.create(
                organization=org, device=bng, name=f"{FIRST_NAMES[i % 20]}{100 + i}@demo-isp", service="pppoe",
                address=f"100.64.{i // 200}.{10 + i}", caller_id=mac(r), started_at=start,
                last_seen=now if active else start + timedelta(hours=r.uniform(0.5, 20)),
                ended_at=None if active else start + timedelta(hours=r.uniform(0.5, 20)), active=active)
        vpn = self.devices["vpn-nbo-chr"][0]
        for i in range(6):
            PPPSession.objects.create(organization=org, device=vpn, name=f"staff-{FIRST_NAMES[i]}", service="wireguard" if i % 2 else "sstp",
                                      address=f"10.99.0.{10 + i}", caller_id=f"203.0.113.{150 + i}",
                                      started_at=now - timedelta(hours=r.uniform(0.5, 9)), last_seen=now, active=True)
        for ap_name, count in (("ap-wsl-sector1", 34), ("ap-wsl-sector2", 27)):
            ap = self.devices[ap_name][0]
            r = rng_for("wifi", ap_name)
            for i in range(count):
                m = mac(r)
                first = now - timedelta(days=r.uniform(1, 30))
                WirelessClient.objects.create(organization=org, device=ap, mac_address=m, interface="wlan1",
                                              signal_dbm=r.randint(-79, -52), uptime_seconds=r.randint(600, 600000),
                                              first_seen=first, last_seen=now, active=True)
                KnownMac.objects.create(organization=org, mac_address=m, hostname=f"cpe-{FIRST_NAMES[i % 20]}-{i}",
                                        vendor_hint="MikroTik" if i % 3 else "Ubiquiti", first_seen=first, last_seen=now,
                                        seen_on=ap, source="wireless", trusted=i % 7 != 0)
        for edge in ("edge-msa-rb1", "edge-ksm-rb1"):
            device, *_rest, down_at, _site = self.devices[edge]
            r = rng_for("dhcp", edge)
            subnet = "192.168.88" if edge == "edge-msa-rb1" else "192.168.89"
            for i in range(18):
                DhcpLease.objects.create(organization=org, device=device, address=f"{subnet}.{20 + i}", mac_address=mac(r),
                                         hostname=f"{FIRST_NAMES[i]}-laptop" if i % 2 else f"phone-{i}", status="bound",
                                         server="dhcp-lan", last_seen=down_at or now)
        for name, (device, *_rest) in self.devices.items():
            if device.vendor == "mikrotik" and device.device_type in ("router", "vpn_gateway"):
                r = rng_for("rs", name)
                RouterState.objects.create(organization=org, device=device, firewall_sha256=hashlib.sha256(name.encode()).hexdigest(),
                                           filter_rules=r.randint(18, 90), nat_rules=r.randint(2, 30),
                                           address_list_entries=r.randint(0, 4000), routes=r.randint(12, 900),
                                           simple_queues=r.randint(0, 500) if name == "bng-nbo-01" else r.randint(0, 20))

    def event(self, org, device, kind, severity, message, at, data=None, interface=None):
        e = DeviceEvent.objects.create(organization=org, device=device, kind=kind, severity=severity,
                                       message=message, data=data or {}, interface=interface)
        DeviceEvent.objects.filter(pk=e.pk).update(created_at=at, updated_at=at)
        return e

    def seed_events_and_alerts(self, org, user):
        now, K = self.now, DeviceEvent.Kind
        d = {n: v[0] for n, v in self.devices.items()}
        down_at = self.devices["edge-ksm-rb1"][3]
        self.event(org, d["edge-ksm-rb1"], K.STATUS_CHANGE, "critical", "edge-ksm-rb1 changed from UP to DOWN", down_at,
                   {"from": "up", "to": "down"})
        self.event(org, d["edge-ksm-rb1"], K.LINK_DOWN, "warning", "edge-ksm-rb1: ether1 went down", down_at - timedelta(minutes=1),
                   interface=self.ifaces[("edge-ksm-rb1", "ether1")])
        self.event(org, d["edge-msa-rb1"], K.REBOOT, "warning", "edge-msa-rb1 rebooted (uptime reset)", now - timedelta(days=2, hours=5))
        self.event(org, d["bng-nbo-01"], K.THRESHOLD, "warning", "bng-nbo-01: CPU above 85% for 5 minutes", now - timedelta(minutes=47))
        self.event(org, d["core-nbo-ccr2"], K.LINK_DOWN, "warning", "core-nbo-ccr2: sfp-sfpplus1 went down", now - timedelta(hours=26),
                   interface=self.ifaces[("core-nbo-ccr2", "sfp-sfpplus1")])
        self.event(org, d["core-nbo-ccr2"], K.LINK_UP, "info", "core-nbo-ccr2: sfp-sfpplus1 is up", now - timedelta(hours=25, minutes=38),
                   interface=self.ifaces[("core-nbo-ccr2", "sfp-sfpplus1")])
        self.event(org, d["core-nbo-ccr1"], K.FIREWALL_CHANGE, "info", "core-nbo-ccr1: firewall filter rules changed (52 → 54)",
                   now - timedelta(hours=9))
        self.event(org, d["vpn-nbo-chr"], K.VPN_CONNECTED, "info", "vpn-nbo-chr: staff-amina connected (sstp)", now - timedelta(hours=2))
        self.event(org, d["ap-wsl-sector1"], K.NEW_MAC, "info", "New MAC 02:5E:11:A0:3C:91 seen on ap-wsl-sector1", now - timedelta(hours=6))
        self.event(org, d["dist-msa-crs1"], K.VERSION_CHANGE, "info", "dist-msa-crs1: RouterOS 7.15.3 → 7.16.2", now - timedelta(days=5))

        channel = NotificationChannel.objects.create(organization=org, name="Dashboard (in-app)", kind=NotificationChannel.Kind.IN_APP,
                                                     min_severity="warning")
        # The in-app channel has no secret. Store it empty (read back as {}) rather than encrypted, so the
        # seed writes nothing that depends on FIELD_ENCRYPTION_KEYS and can run from any machine.
        with connection.cursor() as cur:
            cur.execute(f"UPDATE {NotificationChannel._meta.db_table} SET secret = '' WHERE id = %s", [channel.pk])
        r_down = AlertRule.objects.create(organization=org, name="Device down", trigger=AlertRule.Trigger.DEVICE_STATUS,
                                          severity="critical", statuses=["down"], all_devices=True, repeat_minutes=60)
        r_cpu = AlertRule.objects.create(organization=org, name="High CPU", trigger=AlertRule.Trigger.METRIC, severity="warning",
                                         metric="cpu.load_pct", operator=">=", threshold=85, for_cycles=5, all_devices=True)
        r_link = AlertRule.objects.create(organization=org, name="Uplink down", trigger=AlertRule.Trigger.EVENT, severity="warning",
                                          event_kinds=["link_down"], all_devices=True)
        for rule in (r_down, r_cpu, r_link):
            rule.channels.add(channel)

        def incident(rule, device, title, severity, status, first, iface=None, ack=None, resolved=None, occurrences=1):
            inc = Incident.objects.create(
                organization=org, rule=rule, device=device, interface=iface, severity=severity, status=status, title=title,
                detail=title, fingerprint=f"{rule.pk}:{device.pk}:{iface.pk if iface else ''}", first_seen=first,
                last_seen=resolved or now, occurrences=occurrences, acknowledged_by=user if ack else None, acknowledged_at=ack,
                resolved_by=user if resolved else None, resolved_at=resolved)
            for action, at, msg in [("opened", first, title)] + ([("acknowledged", ack, "Looking into it")] if ack else []) + \
                    ([("resolved", resolved, "Link restored")] if resolved else []):
                a = IncidentActivity.objects.create(incident=inc, actor=user if action != "opened" else None, action=action, message=msg)
                IncidentActivity.objects.filter(pk=a.pk).update(created_at=at)
            Incident.objects.filter(pk=inc.pk).update(created_at=first)

        incident(r_down, d["edge-ksm-rb1"], "edge-ksm-rb1 is DOWN", "critical", Incident.Status.OPEN, down_at)
        incident(r_cpu, d["bng-nbo-01"], "bng-nbo-01: cpu.load_pct ≥ 85", "warning", Incident.Status.ACKNOWLEDGED,
                 now - timedelta(minutes=47), ack=now - timedelta(minutes=30), occurrences=3)
        incident(r_link, d["core-nbo-ccr2"], "core-nbo-ccr2: sfp-sfpplus1 went down", "warning", Incident.Status.RESOLVED,
                 now - timedelta(hours=26), iface=self.ifaces[("core-nbo-ccr2", "sfp-sfpplus1")],
                 ack=now - timedelta(hours=25, minutes=55), resolved=now - timedelta(hours=25, minutes=38))

    # ---- metrics -------------------------------------------------------------------------------------
    def series_for(self, name, cpu, extra, site_i):
        r = rng_for("series", name)
        rtt = r.uniform(1.5, 9) if site_i < 2 else r.uniform(14, 32)
        mem = r.uniform(30, 68)
        out = {
            "cpu.load_pct": lambda ts, n: max(1, min(99, cpu * (0.55 + 0.6 * diurnal(ts)) + n.gauss(0, 3))),
            "mem.used_pct": lambda ts, n: max(5, min(97, mem + 4 * diurnal(ts) + n.gauss(0, 0.8))),
            "icmp.rtt_avg_ms": lambda ts, n: max(0.3, rtt * (0.85 + 0.5 * diurnal(ts)) + abs(n.gauss(0, rtt * 0.15))),
            "icmp.loss_pct": lambda ts, n: (n.choice([0, 0, 0, 0, 0, 0, 0, 0, 2, 4]) if site_i else 0),
        }
        if name == "bng-nbo-01":  # climbing CPU over the last hour (the open warning)
            out["cpu.load_pct"] = lambda ts, n: max(1, min(99, cpu * (0.55 + 0.6 * diurnal(ts)) + n.gauss(0, 3) + (
                25 if (self.now - ts) < timedelta(minutes=55) else 0)))
        if name == "ap-wsl-sector2":
            out["icmp.loss_pct"] = lambda ts, n: max(0, n.gauss(10, 4)) if (self.now - ts) < timedelta(hours=2) else n.choice([0, 0, 0, 2])
        for key, base in extra.items():
            out[key] = lambda ts, n, b=base: max(0, round(b * (0.45 + 0.6 * diurnal(ts)) + n.gauss(0, b * 0.03)))
        return out

    def seed_metrics(self, org):
        now = self.now
        start = (now - timedelta(days=HISTORY_DAYS)).replace(minute=0)
        raw_from = now - timedelta(hours=RAW_HOURS)
        open_hour = now.replace(minute=0)
        raw, rollups, buckets = [], [], {}

        def add(device, iface, metric, ts, value):
            value = round(float(value), 3)
            if ts >= raw_from:
                raw.append(MetricSample(organization=org, device=device, interface=iface, name=metric, value=value, ts=ts))
            bucket = ts.replace(minute=0)
            if bucket < open_hour:
                buckets.setdefault((device.pk, iface.pk if iface else None, metric, bucket), []).append(value)

        steps = int((now - start) / STEP)
        for name, (device, cpu, extra, down_at, site_i) in self.devices.items():
            noise = rng_for("noise", name)
            series = self.series_for(name, cpu, extra, site_i)
            ifaces = [i for (dn, _), i in self.ifaces.items() if dn == name]
            for k in range(steps + 1):
                ts = start + k * STEP
                if down_at and ts >= down_at:
                    add(device, None, "icmp.loss_pct", ts, 100)
                    continue
                for metric, fn in series.items():
                    add(device, None, metric, ts, fn(ts, noise))
                for iface in ifaces:
                    peak = 0.62 if iface.is_uplink or "sfp" in iface.name else 0.35
                    util = max(0.2, min(97, 100 * peak * (0.15 + 0.85 * diurnal(ts)) + noise.gauss(0, 2.5)))
                    in_bps = iface.speed_bps * util / 100
                    out_bps = in_bps * noise.uniform(0.08, 0.2)
                    add(device, iface, "if.util_pct", ts, util)
                    add(device, iface, "if.in_bps", ts, in_bps)
                    add(device, iface, "if.out_bps", ts, out_bps)
            for iface in ifaces:  # current rates on the interface rows, as the pollers would leave them
                if not down_at:
                    util = max(0.2, 100 * 0.5 * (0.15 + 0.85 * diurnal(now)))
                    Interface.objects.filter(pk=iface.pk).update(
                        utilization_pct=round(util, 2), in_bps=iface.speed_bps * util / 100, out_bps=iface.speed_bps * util / 700)

        for (dev_id, if_id, metric, bucket), values in buckets.items():
            rollups.append(MetricRollup(organization=org, device_id=dev_id, interface_id=if_id, name=metric, bucket=bucket,
                                        avg=sum(values) / len(values), min=min(values), max=max(values), count=len(values)))
        self.stdout.write(f"writing {len(raw)} raw samples and {len(rollups)} hourly rollups…")
        MetricSample.objects.bulk_create(raw, batch_size=5000)
        MetricRollup.objects.bulk_create(rollups, batch_size=5000)

    # ---- reset -----------------------------------------------------------------------------------------
    def delete_org(self, org):
        with transaction.atomic():
            MetricSample.objects.filter(organization=org).delete()
            MetricRollup.objects.filter(organization=org).delete()
            Incident.objects.filter(organization=org).delete()
            Device.objects.filter(organization=org).delete()  # before the PROTECTed monitoring profiles
            org.delete()
