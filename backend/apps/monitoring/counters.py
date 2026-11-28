"""Counter → rate conversion.

Network devices expose monotonically increasing octet counters (IF-MIB ifInOctets/ifHCInOctets,
RouterOS rx-byte). Bandwidth is the delta between two readings divided by elapsed time. Edge cases:

* 32-bit counters wrap at 2^32 (every ~34 s at 1 Gbit/s). A single wrap is corrected.
* 64-bit counters never wrap in practice, so a decrease means the counter reset (reboot, interface
  re-created, counters cleared). No rate can be computed for that interval.
* Results above the link speed (+10 % tolerance) are discarded as bogus (e.g. a wrap misread as a reset).
"""
from dataclasses import dataclass
from typing import Optional

MAX32 = 2**32
MAX64 = 2**64


@dataclass
class RateResult:
    rate: Optional[float]  # units per second; None = not computable this interval
    reason: str = "ok"


def counter_delta(prev: int, curr: int, bits: int) -> Optional[int]:
    if curr >= prev:
        return curr - prev
    if bits == 32:
        return curr + MAX32 - prev  # single wrap
    return None  # 64-bit decrease == reset


def counter_rate(prev: Optional[int], curr: Optional[int], seconds: float, bits: int = 64, max_rate: Optional[float] = None) -> RateResult:
    if prev is None or curr is None:
        return RateResult(None, "no-baseline")
    if seconds <= 0:
        return RateResult(None, "non-positive-interval")
    delta = counter_delta(int(prev), int(curr), bits)
    if delta is None:
        return RateResult(None, "counter-reset")
    rate = delta / seconds
    if max_rate is not None and max_rate > 0 and rate > max_rate * 1.1:
        return RateResult(None, "exceeds-link-speed")
    return RateResult(rate)


def bps(prev_octets, curr_octets, seconds, bits=64, speed_bps=None) -> RateResult:
    """Octet counters → bits per second, bounded by link speed when known."""
    max_octets_rate = speed_bps / 8 if speed_bps else None
    result = counter_rate(prev_octets, curr_octets, seconds, bits, max_octets_rate)
    if result.rate is not None:
        result.rate *= 8
    return result


def utilisation(bits_per_second: Optional[float], speed_bps: Optional[int]) -> Optional[float]:
    if bits_per_second is None or not speed_bps:
        return None
    return round(min(100.0, bits_per_second / speed_bps * 100), 2)
