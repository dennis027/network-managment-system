"""ICMP echo collector.

Uses unprivileged ICMP datagram sockets (Linux `net.ipv4.ping_group_range`), so workers need neither
root nor CAP_NET_RAW. Many hosts are probed concurrently from one task via asyncio.
"""
import asyncio

from django.conf import settings
from icmplib import async_multiping
from icmplib.exceptions import ICMPLibError

from .base import CollectorError, PingResult


def _to_result(host) -> PingResult:
    alive = host.packets_received > 0
    return PingResult(
        address=host.address,
        alive=alive,
        sent=host.packets_sent,
        received=host.packets_received,
        loss_pct=round(host.packet_loss * 100, 2),
        rtt_min_ms=round(host.min_rtt, 3) if alive else None,
        rtt_avg_ms=round(host.avg_rtt, 3) if alive else None,
        rtt_max_ms=round(host.max_rtt, 3) if alive else None,
        jitter_ms=round(host.jitter, 3) if alive else None,
    )


def ping_many(addresses, count=None, timeout=None, concurrency=50) -> dict:
    if not addresses:
        return {}
    try:
        hosts = asyncio.run(
            async_multiping(
                list(addresses),
                count=count or settings.ICMP_PING_COUNT,
                interval=0.2,
                timeout=timeout or settings.ICMP_TIMEOUT,
                concurrent_tasks=concurrency,
                privileged=settings.ICMP_PRIVILEGED,
            )
        )
    except (ICMPLibError, OSError) as exc:
        raise CollectorError(f"ICMP unavailable on this worker: {exc.__class__.__name__}: {exc}") from exc
    return {h.address: _to_result(h) for h in hosts}
