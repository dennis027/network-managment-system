"""Persist collector detail (reading.extra) and raise security-visibility events.

Called from monitoring.ingest.ingest_reading inside its transaction. The first poll of a device is a
baseline: it records state without emitting "new" events.
"""
from datetime import timedelta

from django.db.models import Q

from apps.devices.models import Device, DeviceEvent, Interface
from apps.devices.services import add_event

from .models import DhcpLease, KnownMac, Neighbor, PPPSession, RouterState, WirelessClient

NEW_MAC_EVENT_CAP = 20
VPN_SERVICES = {"l2tp", "pptp", "ovpn", "sstp", "wireguard"}
LAST_SEEN_GRANULARITY = timedelta(minutes=30)


def ingest_extras(device: Device, source: str, extra: dict, now):
    if "ppp_sessions" in extra:
        _sessions(device, extra["ppp_sessions"], now)
    if "wireless_clients" in extra:
        _wireless(device, extra["wireless_clients"], now)
    if "dhcp_leases" in extra:
        _leases(device, extra["dhcp_leases"], now)
    macs = []
    macs += [(r["mac"], r["address"], "", "arp") for r in extra.get("arp", [])]
    macs += [(r["mac"], r["address"], r["hostname"], "dhcp") for r in extra.get("dhcp_leases", []) if r.get("mac")]
    macs += [(r["mac"], "", "", "wireless") for r in extra.get("wireless_clients", []) if r.get("mac")]
    if macs:
        _known_macs(device, macs, now)
    if "neighbors" in extra:
        _neighbours(device, source, extra["neighbors"], now)
    if "router_state" in extra:
        _router_state(device, extra["router_state"])


def _sessions(device, rows, now):
    active = {(s.name, s.service): s for s in PPPSession.objects.filter(device=device, active=True)}
    baseline = not PPPSession.objects.filter(device=device).exists()
    seen = set()
    new = []
    for r in rows:
        key = (r["name"][:128], r["service"][:16])
        if key in seen:
            continue
        seen.add(key)
        if key in active:
            continue
        started = now - timedelta(seconds=r["uptime_seconds"]) if r.get("uptime_seconds") else now
        new.append(PPPSession(organization_id=device.organization_id, device=device, name=key[0], service=key[1],
                              address=r.get("address", "")[:64], caller_id=r.get("caller_id", "")[:64],
                              started_at=started, last_seen=now))
        if not baseline and key[1] in VPN_SERVICES:
            add_event(device, DeviceEvent.Kind.VPN_CONNECTED,
                      f"{device.name}: {key[1].upper()} session '{key[0]}' connected from {r.get('address') or 'unknown'}",
                      data={"user": key[0], "service": key[1], "address": r.get("address", "")})
    PPPSession.objects.bulk_create(new, batch_size=1000)
    ended = [s for k, s in active.items() if k not in seen]
    for s in ended:
        s.active, s.ended_at = False, now
        if s.service in VPN_SERVICES:
            add_event(device, DeviceEvent.Kind.VPN_DISCONNECTED,
                      f"{device.name}: {s.service.upper()} session '{s.name}' ended after {int((now - s.started_at).total_seconds())}s",
                      data={"user": s.name, "service": s.service})
    PPPSession.objects.bulk_update(ended, ["active", "ended_at"], batch_size=1000)
    PPPSession.objects.filter(device=device, active=True, last_seen__lt=now - LAST_SEEN_GRANULARITY).update(last_seen=now)


def _signal(raw):
    import re

    m = re.match(r"^(-?\d+)", raw or "")
    return int(m.group(1)) if m else None


def _wireless(device, rows, now):
    existing = {c.mac_address: c for c in WirelessClient.objects.filter(device=device)}
    seen, create, update = set(), [], []
    for r in rows:
        mac = r["mac"][:17]
        if not mac or mac in seen:
            continue
        seen.add(mac)
        c = existing.get(mac)
        if c is None:
            create.append(WirelessClient(organization_id=device.organization_id, device=device, mac_address=mac,
                                         interface=r.get("interface", "")[:64], signal_dbm=_signal(r.get("signal")),
                                         uptime_seconds=r.get("uptime_seconds"), first_seen=now, last_seen=now))
        else:
            c.interface, c.signal_dbm, c.uptime_seconds = r.get("interface", "")[:64], _signal(r.get("signal")), r.get("uptime_seconds")
            c.last_seen, c.active = now, True
            update.append(c)
    gone = [c for m, c in existing.items() if m not in seen and c.active]
    for c in gone:
        c.active = False
    WirelessClient.objects.bulk_create(create, batch_size=1000)
    WirelessClient.objects.bulk_update(update + gone, ["interface", "signal_dbm", "uptime_seconds", "last_seen", "active"], batch_size=1000)


def _leases(device, rows, now):
    existing = {l.address: l for l in DhcpLease.objects.filter(device=device)}
    seen, create, update = set(), [], []
    for r in rows:
        addr = r["address"][:64]
        if not addr or addr in seen:
            continue
        seen.add(addr)
        lease = existing.get(addr) or DhcpLease(organization_id=device.organization_id, device=device, address=addr)
        lease.mac_address, lease.hostname = r.get("mac", "")[:17], r.get("hostname", "")[:128]
        lease.status, lease.server, lease.last_seen = r.get("status", "")[:24], r.get("server", "")[:64], now
        (update if lease.pk else create).append(lease)
    DhcpLease.objects.bulk_create(create, batch_size=1000)
    DhcpLease.objects.bulk_update(update, ["mac_address", "hostname", "status", "server", "last_seen"], batch_size=1000)
    DhcpLease.objects.filter(device=device).exclude(address__in=seen).delete()


def _known_macs(device, macs, now):
    org_id = device.organization_id
    baseline = not KnownMac.objects.filter(organization_id=org_id).exists()
    by_mac = {}
    for mac, ip, host, src in macs:
        mac = (mac or "").lower()[:17]
        if len(mac) != 17 or mac in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
            continue
        cur = by_mac.get(mac)
        if cur is None or (host and not cur[1]):
            by_mac[mac] = (ip[:64], host[:128], src)
    existing = {k.mac_address: k for k in KnownMac.objects.filter(organization_id=org_id, mac_address__in=list(by_mac))}
    create, refresh = [], []
    for mac, (ip, host, src) in by_mac.items():
        k = existing.get(mac)
        if k is None:
            create.append(KnownMac(organization_id=org_id, mac_address=mac, ip_address=ip, hostname=host, source=src,
                                   seen_on=device, first_seen=now, last_seen=now))
        elif now - k.last_seen > LAST_SEEN_GRANULARITY or (ip and ip != k.ip_address) or (host and host != k.hostname):
            k.last_seen, k.ip_address, k.hostname, k.seen_on = now, ip or k.ip_address, host or k.hostname, device
            refresh.append(k)
    KnownMac.objects.bulk_create(create, batch_size=1000, ignore_conflicts=True)
    KnownMac.objects.bulk_update(refresh, ["last_seen", "ip_address", "hostname", "seen_on"], batch_size=1000)
    if baseline or not create:
        return
    for k in create[:NEW_MAC_EVENT_CAP]:
        add_event(device, DeviceEvent.Kind.NEW_MAC,
                  f"New device on the network: {k.mac_address}" + (f" ({k.hostname})" if k.hostname else "") + (f" at {k.ip_address}" if k.ip_address else "") + f", seen via {k.source} on {device.name}",
                  severity=DeviceEvent.Severity.WARNING, data={"mac": k.mac_address, "ip": k.ip_address, "hostname": k.hostname, "source": k.source})
    if len(create) > NEW_MAC_EVENT_CAP:
        add_event(device, DeviceEvent.Kind.NEW_MAC, f"{len(create) - NEW_MAC_EVENT_CAP} more new MAC addresses seen on {device.name}",
                  severity=DeviceEvent.Severity.WARNING, data={"count": len(create) - NEW_MAC_EVENT_CAP})


def resolve_device(org_id, address="", mac="", name=""):
    if address:
        d = Device.objects.filter(organization_id=org_id, management_ip=address).first()
        if d:
            return d
    if mac:
        i = Interface.objects.filter(organization_id=org_id, mac_address__iexact=mac).select_related("device").first()
        if i:
            return i.device
        d = Device.objects.filter(organization_id=org_id, mac_address__iexact=mac).first()
        if d:
            return d
    if name:
        return Device.objects.filter(organization_id=org_id).filter(Q(sys_name__iexact=name) | Q(name__iexact=name)).first()
    return None


def _neighbours(device, source, rows, now):
    protocols = {r["protocol"] for r in rows} | ({"lldp", "cdp"} if source == "snmp" else {"mndp"})
    Neighbor.objects.filter(device=device, protocol__in=protocols).delete()
    objs, seen = [], set()
    for r in rows[:2000]:
        key = (r["protocol"], r["local_interface"][:128], r["remote_name"][:255], r["remote_port"][:128])
        if key in seen:
            continue
        seen.add(key)
        remote = resolve_device(device.organization_id, r.get("remote_address", ""), r.get("remote_mac", ""), r.get("remote_name", ""))
        objs.append(Neighbor(
            organization_id=device.organization_id, device=device, protocol=key[0], local_interface=key[1], remote_name=key[2],
            remote_port=key[3], remote_address=r.get("remote_address", "")[:64], remote_mac=r.get("remote_mac", "")[:17],
            remote_platform=r.get("remote_platform", "")[:128], remote_device=remote if remote and remote.pk != device.pk else None,
            last_seen=now,
        ))
    Neighbor.objects.bulk_create(objs)


def _router_state(device, state):
    rs, created = RouterState.objects.get_or_create(device=device, defaults={"organization_id": device.organization_id})
    old = rs.firewall_sha256
    for k, v in state.items():
        setattr(rs, k, v)
    rs.save()
    if old and old != state.get("firewall_sha256"):
        add_event(device, DeviceEvent.Kind.FIREWALL_CHANGE,
                  f"{device.name}: firewall rules changed ({state.get('filter_rules')} filter, {state.get('nat_rules')} NAT)",
                  severity=DeviceEvent.Severity.WARNING, data={"filter_rules": state.get("filter_rules"), "nat_rules": state.get("nat_rules")})
