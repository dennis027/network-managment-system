"""In-memory per-minute aggregation of flow records, flushed to FlowSummary/FlowTalker."""
from collections import defaultdict
from datetime import datetime, timezone

from .models import FlowSummary, FlowTalker

TOP_N = 50
PROTO = {1: "icmp", 6: "tcp", 17: "udp", 47: "gre", 50: "esp", 58: "icmpv6"}


def app_key(rec):
    port = min(rec.sport, rec.dport) if rec.sport and rec.dport else (rec.dport or rec.sport)
    name = PROTO.get(rec.protocol, str(rec.protocol))
    return f"{name}/{port}" if rec.protocol in (6, 17) and port else name


class Aggregator:
    def __init__(self):
        self.buckets = defaultdict(lambda: {"bytes": 0, "packets": 0, "flows": 0,
                                            "src": defaultdict(lambda: [0, 0]), "dst": defaultdict(lambda: [0, 0]),
                                            "app": defaultdict(lambda: [0, 0])})

    @staticmethod
    def minute(ts=None):
        ts = ts or datetime.now(timezone.utc)
        return ts.replace(second=0, microsecond=0)

    def add(self, org_id, device_id, records, ts=None):
        b = self.buckets[(org_id, device_id, self.minute(ts))]
        for r in records:
            b["bytes"] += r.bytes
            b["packets"] += r.packets
            b["flows"] += 1
            for kind, key in (("src", r.src), ("dst", r.dst), ("app", app_key(r))):
                acc = b[kind][key]
                acc[0] += r.bytes
                acc[1] += r.packets

    def flush(self, before=None):
        """Write and drop every bucket older than `before` (default: the current minute)."""
        before = before or self.minute()
        ready = [k for k in self.buckets if k[2] < before]
        summaries, talkers = [], []
        for key in ready:
            org_id, device_id, bucket = key
            b = self.buckets.pop(key)
            summaries.append(FlowSummary(organization_id=org_id, device_id=device_id, bucket=bucket,
                                         bytes=b["bytes"], packets=b["packets"], flows=b["flows"]))
            for kind in ("src", "dst", "app"):
                top = sorted(b[kind].items(), key=lambda kv: kv[1][0], reverse=True)[:TOP_N]
                talkers += [FlowTalker(organization_id=org_id, device_id=device_id, bucket=bucket, kind=kind, key=k[:64],
                                       bytes=v[0], packets=v[1]) for k, v in top]
        FlowSummary.objects.bulk_create(summaries, update_conflicts=True, unique_fields=["device", "bucket"],
                                        update_fields=["bytes", "packets", "flows"])
        FlowTalker.objects.bulk_create(talkers, batch_size=2000)
        return len(summaries)
