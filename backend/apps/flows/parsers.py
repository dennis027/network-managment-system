"""Flow export parsers: NetFlow v5, NetFlow v9, IPFIX (v10) and sFlow v5.

Each parser turns one UDP datagram into FlowRecords. v9/IPFIX are template-based: templates arrive in
their own sets and are cached per (exporter, observation domain, template id); data that arrives before
its template is dropped (exporters resend templates periodically).
"""
import ipaddress
import struct
from dataclasses import dataclass


@dataclass
class FlowRecord:
    src: str
    dst: str
    protocol: int
    sport: int
    dport: int
    bytes: int
    packets: int


class ParseError(ValueError):
    pass


def _ip4(b):
    return str(ipaddress.IPv4Address(b))


def _ip6(b):
    return str(ipaddress.IPv6Address(b))


# ---------------------------------------------------------------------------------------------- v5
V5_HEADER = struct.Struct("!HHIIIIBBH")
V5_RECORD = struct.Struct("!4s4s4sHHIIIIHHBBBBHHBBH")


def parse_v5(data: bytes):
    if len(data) < V5_HEADER.size:
        raise ParseError("short v5 header")
    version, count, _up, _secs, _nsecs, _seq, _etype, _eid, sampling = V5_HEADER.unpack_from(data)
    rate = sampling & 0x3FFF or 1
    if count > 30 or len(data) < V5_HEADER.size + count * V5_RECORD.size:
        raise ParseError("bad v5 record count")
    out = []
    for i in range(count):
        r = V5_RECORD.unpack_from(data, V5_HEADER.size + i * V5_RECORD.size)
        src, dst, _nh, _in, _out, pkts, octets, _f, _l, sport, dport, _p1, _flags, proto = r[:14]
        out.append(FlowRecord(_ip4(src), _ip4(dst), proto, sport, dport, octets * rate, pkts * rate))
    return out


# ---------------------------------------------------------------------------------------------- v9 / IPFIX
# Information element IDs shared by v9 and IPFIX for the fields we use.
IE_BYTES, IE_PKTS, IE_PROTO, IE_SPORT, IE_SRC4, IE_DPORT, IE_DST4 = 1, 2, 4, 7, 8, 11, 12
IE_SRC6, IE_DST6, IE_OUT_BYTES, IE_OUT_PKTS = 27, 28, 23, 24
IE_SAMPLING_INTERVAL, IE_SAMPLING_PACKET_INTERVAL = 34, 305


class TemplateCache:
    def __init__(self, max_templates=10000):
        self.templates = {}
        self.max = max_templates

    def put(self, key, fields):
        if len(self.templates) >= self.max and key not in self.templates:
            self.templates.pop(next(iter(self.templates)))
        self.templates[key] = fields

    def get(self, key):
        return self.templates.get(key)


def _uint(b):
    return int.from_bytes(b, "big")


def _decode_record(fields, data, offset, end):
    """fields: [(ie_id, length)] with length 65535 = variable (IPFIX). Returns (values, new_offset)."""
    values = {}
    for ie, length in fields:
        if length == 65535:
            if offset >= end:
                raise ParseError("truncated varlen")
            length = data[offset]
            offset += 1
            if length == 255:
                length = struct.unpack_from("!H", data, offset)[0]
                offset += 2
        if offset + length > end:
            raise ParseError("truncated record")
        values[ie] = data[offset:offset + length]
        offset += length
    return values, offset


def _record_from(values, rate):
    if IE_SRC4 in values and IE_DST4 in values:
        src, dst = _ip4(values[IE_SRC4]), _ip4(values[IE_DST4])
    elif IE_SRC6 in values and IE_DST6 in values:
        src, dst = _ip6(values[IE_SRC6]), _ip6(values[IE_DST6])
    else:
        return None
    octets = _uint(values.get(IE_BYTES) or values.get(IE_OUT_BYTES) or b"\x00")
    pkts = _uint(values.get(IE_PKTS) or values.get(IE_OUT_PKTS) or b"\x00")
    return FlowRecord(src, dst, _uint(values.get(IE_PROTO, b"\x00")), _uint(values.get(IE_SPORT, b"\x00")),
                      _uint(values.get(IE_DPORT, b"\x00")), octets * rate, pkts * rate)


def parse_v9(data: bytes, exporter: str, cache: TemplateCache, rate: int = 1):
    if len(data) < 20:
        raise ParseError("short v9 header")
    source_id = struct.unpack_from("!I", data, 16)[0]
    return _parse_sets(data, 20, len(data), exporter, source_id, cache, rate, template_set_ids=(0,), options_ids=(1,), ipfix=False)


def parse_ipfix(data: bytes, exporter: str, cache: TemplateCache, rate: int = 1):
    if len(data) < 16:
        raise ParseError("short IPFIX header")
    length = struct.unpack_from("!H", data, 2)[0]
    domain = struct.unpack_from("!I", data, 12)[0]
    end = min(length, len(data))
    return _parse_sets(data, 16, end, exporter, domain, cache, rate, template_set_ids=(2,), options_ids=(3,), ipfix=True)


def _parse_sets(data, offset, end, exporter, domain, cache, rate, template_set_ids, options_ids, ipfix):
    out = []
    while offset + 4 <= end:
        set_id, set_len = struct.unpack_from("!HH", data, offset)
        if set_len < 4 or offset + set_len > end:
            raise ParseError("bad set length")
        body, set_end = offset + 4, offset + set_len
        if set_id in template_set_ids:
            p = body
            while p + 4 <= set_end:
                tid, count = struct.unpack_from("!HH", data, p)
                p += 4
                fields = []
                for _ in range(count):
                    ie, flen = struct.unpack_from("!HH", data, p)
                    p += 4
                    if ipfix and ie & 0x8000:  # enterprise-specific: skip the PEN, keep length
                        p += 4
                        ie = 0x10000 | (ie & 0x7FFF)
                    fields.append((ie, flen))
                cache.put((exporter, domain, tid), fields)
                if tid == 0:
                    break
        elif set_id in options_ids:
            pass  # options templates (sampler config etc.) — device-level sampling rate is used instead
        elif set_id >= 256:
            fields = cache.get((exporter, domain, set_id))
            if fields:
                min_len = sum(1 if l == 65535 else l for _, l in fields)
                p = body
                while p + min_len <= set_end and min_len > 0:
                    values, p = _decode_record(fields, data, p, set_end)
                    rec = _record_from(values, rate)
                    if rec:
                        out.append(rec)
        offset = set_end
    return out


# ---------------------------------------------------------------------------------------------- sFlow v5
def _parse_header(raw: bytes):
    """Ethernet (+802.1Q) → IPv4/IPv6 → TCP/UDP ports."""
    if len(raw) < 14:
        return None
    eth_type = struct.unpack_from("!H", raw, 12)[0]
    off = 14
    while eth_type in (0x8100, 0x88A8) and len(raw) >= off + 4:
        eth_type = struct.unpack_from("!H", raw, off + 2)[0]
        off += 4
    if eth_type == 0x0800 and len(raw) >= off + 20:
        ihl = (raw[off] & 0x0F) * 4
        proto = raw[off + 9]
        src, dst = _ip4(raw[off + 12:off + 16]), _ip4(raw[off + 16:off + 20])
        l4 = off + ihl
    elif eth_type == 0x86DD and len(raw) >= off + 40:
        proto = raw[off + 6]
        src, dst = _ip6(raw[off + 8:off + 24]), _ip6(raw[off + 24:off + 40])
        l4 = off + 40
    else:
        return None
    sport = dport = 0
    if proto in (6, 17) and len(raw) >= l4 + 4:
        sport, dport = struct.unpack_from("!HH", raw, l4)
    return src, dst, proto, sport, dport


def parse_sflow(data: bytes):
    if len(data) < 28:
        raise ParseError("short sFlow header")
    version, addr_type = struct.unpack_from("!II", data, 0)
    if version != 5:
        raise ParseError("not sFlow v5")
    off = 8 + (4 if addr_type == 1 else 16)
    off += 12  # sub-agent id, sequence, uptime
    (nsamples,) = struct.unpack_from("!I", data, off)
    off += 4
    out = []
    for _ in range(min(nsamples, 256)):
        if off + 8 > len(data):
            break
        fmt, length = struct.unpack_from("!II", data, off)
        body, nxt = off + 8, off + 8 + length
        if nxt > len(data):
            raise ParseError("truncated sample")
        enterprise, sformat = fmt >> 12, fmt & 0xFFF
        if enterprise == 0 and sformat in (1, 3):
            p = body
            if sformat == 1:
                _seq, _src, rate, _pool, _drops, _in, _out, nrec = struct.unpack_from("!IIIIIIII", data, p)
                p += 32
            else:
                _seq, _st, _si, rate, _pool, _drops, _if, _i, _of, _o, nrec = struct.unpack_from("!IIIIIIIIIII", data, p)
                p += 44
            rate = rate or 1
            for _ in range(min(nrec, 64)):
                rfmt, rlen = struct.unpack_from("!II", data, p)
                rbody = p + 8
                if rfmt == 1:  # raw packet header
                    hproto, frame_len, _stripped, hsize = struct.unpack_from("!IIII", data, rbody)
                    if hproto == 1:
                        parsed = _parse_header(data[rbody + 16:rbody + 16 + hsize])
                        if parsed:
                            src, dst, proto, sport, dport = parsed
                            out.append(FlowRecord(src, dst, proto, sport, dport, frame_len * rate, rate))
                p = rbody + rlen
        off = nxt
    return out


def parse(data: bytes, exporter: str, cache: TemplateCache, rate: int = 1):
    """Detect format from the version field."""
    if len(data) < 4:
        raise ParseError("datagram too short")
    version = struct.unpack_from("!H", data, 0)[0]
    if version == 5:
        return parse_v5(data) if rate == 1 else [FlowRecord(r.src, r.dst, r.protocol, r.sport, r.dport, r.bytes * rate, r.packets * rate) for r in parse_v5(data)]
    if version == 9:
        return parse_v9(data, exporter, cache, rate)
    if version == 10:
        return parse_ipfix(data, exporter, cache, rate)
    if struct.unpack_from("!I", data, 0)[0] == 5:
        return parse_sflow(data)
    raise ParseError(f"unknown flow format (version {version})")
