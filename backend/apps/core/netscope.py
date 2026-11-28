"""Network-scope guard (SSRF / unauthorised scanning protection).

A tenant may only poll or scan an address that is
  1. inside one of its *authorised networks*, and
  2. outside the platform deny-list (loopback, link-local/cloud-metadata, multicast, the platform's own
     internal Docker networks, ...).

Checked when a device/discovery job is created AND again by workers right before any packet is sent,
so changing the authorised networks later immediately stops polling of out-of-scope devices.
Only literal IP addresses are accepted for polling targets: no hostnames, so DNS rebinding is moot.
"""
import ipaddress
from typing import Iterable, Union

from django.conf import settings

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]
IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


class ScopeError(ValueError):
    pass


def deny_networks() -> list:
    return [ipaddress.ip_network(c, strict=False) for c in settings.MONITORING_DENY_CIDRS]


def parse_ip(value: str) -> IPAddress:
    try:
        return ipaddress.ip_address(str(value).strip())
    except ValueError as exc:
        raise ScopeError(f"'{value}' is not a valid IP address") from exc


def parse_network(value: str) -> IPNetwork:
    try:
        return ipaddress.ip_network(str(value).strip(), strict=False)
    except ValueError as exc:
        raise ScopeError(f"'{value}' is not a valid network (CIDR)") from exc


def is_denied_ip(ip: IPAddress) -> bool:
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in deny_networks() if net.version == ip.version)


def overlaps_denied(net: IPNetwork) -> bool:
    return any(net.overlaps(d) for d in deny_networks() if d.version == net.version)


def assert_ip_in_scope(ip_value: str, authorised: Iterable[str]) -> IPAddress:
    ip = parse_ip(ip_value)
    if is_denied_ip(ip):
        raise ScopeError(f"{ip} is in a network the platform never monitors")
    for cidr in authorised:
        net = parse_network(cidr)
        if net.version == ip.version and ip in net:
            return ip
    raise ScopeError(f"{ip} is not inside any of the organisation's authorised networks")


def assert_network_in_scope(cidr_value: str, authorised: Iterable[str], max_hosts: int) -> IPNetwork:
    net = parse_network(cidr_value)
    if overlaps_denied(net):
        raise ScopeError(f"{net} overlaps a network the platform never scans")
    if net.num_addresses > max_hosts:
        raise ScopeError(f"{net} has {net.num_addresses} addresses; the limit is {max_hosts}")
    for cidr in authorised:
        auth = parse_network(cidr)
        if auth.version == net.version and net.subnet_of(auth):
            return net
    raise ScopeError(f"{net} is not fully inside one of the organisation's authorised networks")


def validate_authorised_network(cidr_value: str) -> IPNetwork:
    net = parse_network(cidr_value)
    # Partial overlap is allowed (e.g. 172.16.0.0/12 containing the platform's Docker subnet): the
    # per-address check still refuses denied hosts. A network entirely inside the deny-list is useless.
    if any(d.version == net.version and net.subnet_of(d) for d in deny_networks()):
        raise ScopeError(f"{net} is inside a network the platform never monitors")
    min_prefix = 8 if net.version == 4 else 32
    if net.prefixlen < min_prefix:
        raise ScopeError(f"Authorised networks must be /{min_prefix} or smaller")
    return net


def hosts(net: IPNetwork) -> list:
    return [str(h) for h in (net.hosts() if net.num_addresses > 2 else net)]
