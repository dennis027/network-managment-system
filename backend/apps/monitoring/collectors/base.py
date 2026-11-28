"""Collector result types shared by ICMP/SNMP/RouterOS collectors and the ingestion pipeline.

Collectors only *read* from devices and return plain data. They never touch the database; that keeps them
testable against simulators and keeps all persistence logic in `ingest.py`.
"""
from dataclasses import dataclass, field
from typing import Optional


class CollectorError(Exception):
    """Expected failure talking to a device (timeout, auth, refused). Message is safe to store/show."""


class AuthenticationError(CollectorError):
    pass


@dataclass
class InterfaceReading:
    name: str
    if_index: Optional[int] = None
    description: str = ""
    if_type: str = ""
    mac_address: str = ""
    speed_bps: Optional[int] = None
    admin_up: Optional[bool] = None
    oper_up: Optional[bool] = None
    in_octets: Optional[int] = None
    out_octets: Optional[int] = None
    counter_bits: int = 64
    in_errors: Optional[int] = None
    out_errors: Optional[int] = None
    in_discards: Optional[int] = None
    out_discards: Optional[int] = None


@dataclass
class DeviceReading:
    """Everything one SNMP/RouterOS poll learned."""

    facts: dict = field(default_factory=dict)  # sys_name, sys_description, sys_object_id, vendor, model, os_version, serial_number
    uptime_seconds: Optional[int] = None
    metrics: dict = field(default_factory=dict)  # device-level metric name -> float
    interfaces: list = field(default_factory=list)  # [InterfaceReading]
    extra: dict = field(default_factory=dict)  # collector-specific detail (e.g. PPP session list)


@dataclass
class PingResult:
    address: str
    alive: bool
    sent: int
    received: int
    loss_pct: float
    rtt_min_ms: Optional[float] = None
    rtt_avg_ms: Optional[float] = None
    rtt_max_ms: Optional[float] = None
    jitter_ms: Optional[float] = None
