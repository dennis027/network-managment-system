"""Device health evaluation: up / warning / down with flap damping.

Pure functions over (profile, latest metrics, poll states) so the rules are unit-testable.
"""
from dataclasses import dataclass
from typing import Optional

MGMT_COLLECTORS = ("snmp", "routeros")


@dataclass
class PollView:
    collector: str
    enabled: bool
    consecutive_failures: int
    last_success_at: Optional[object]
    last_error: str = ""


def threshold_reasons(profile, latest: dict) -> list:
    checks = [
        ("icmp.loss_pct", profile.loss_warning_pct, "Packet loss {v:.0f}% ≥ {t:.0f}%"),
        ("icmp.rtt_avg_ms", profile.latency_warning_ms, "Latency {v:.0f} ms ≥ {t:.0f} ms"),
        ("cpu.load_pct", profile.cpu_warning_pct, "CPU {v:.0f}% ≥ {t:.0f}%"),
        ("mem.used_pct", profile.memory_warning_pct, "Memory {v:.0f}% ≥ {t:.0f}%"),
        ("disk.used_pct", profile.disk_warning_pct, "Disk {v:.0f}% ≥ {t:.0f}%"),
        ("temperature.c", profile.temperature_warning_c, "Temperature {v:.0f}°C ≥ {t:.0f}°C"),
        ("cpu.temperature_c", profile.temperature_warning_c, "CPU temperature {v:.0f}°C ≥ {t:.0f}°C"),
    ]
    reasons = []
    for key, threshold, template in checks:
        value = latest.get(key)
        if value is not None and threshold is not None and value >= threshold:
            reasons.append(template.format(v=value, t=threshold))
    return reasons


def evaluate(profile, latest: dict, polls: list, monitoring_enabled: bool = True):
    """Returns (status, reasons)."""
    if not monitoring_enabled:
        return "paused", []
    enabled = [p for p in polls if p.enabled]
    if not enabled:
        return "unknown", ["No collectors enabled"]
    by = {p.collector: p for p in enabled}
    down_after = profile.down_after_failures

    icmp = by.get("icmp")
    mgmt = [by[c] for c in MGMT_COLLECTORS if c in by]
    if icmp is not None:
        if icmp.consecutive_failures >= down_after:
            return "down", [f"No ICMP reply for {icmp.consecutive_failures} consecutive polls"]
        reachable_seen = icmp.last_success_at is not None
    else:
        if mgmt and all(p.consecutive_failures >= down_after for p in mgmt):
            return "down", ["Management protocols not responding"]
        reachable_seen = any(p.last_success_at is not None for p in mgmt)
    if not reachable_seen:
        return "unknown", ["Waiting for first successful poll"]

    reasons = threshold_reasons(profile, latest)
    if icmp is not None and icmp.consecutive_failures:
        # Missed rounds below the DOWN threshold: degraded, not down (flap damping). The 100 % loss of
        # that round is explained by this reason, so drop the generic loss message.
        reasons = [r for r in reasons if not r.startswith("Packet loss")]
        reasons.insert(0, f"No ICMP reply ({icmp.consecutive_failures}/{down_after} before DOWN)")
    for p in mgmt:
        if p.consecutive_failures >= down_after:
            label = "SNMP" if p.collector == "snmp" else "RouterOS API"
            reasons.append(f"{label} not responding: {p.last_error}"[:200])
    return ("warning" if reasons else "up"), reasons
