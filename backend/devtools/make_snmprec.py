"""Generate the snmpsim data file for the lab "MikroTik over SNMP" agent — LAB USE ONLY.

snmpsim serves this file as a real SNMP v2c/v3 agent; counters grow over time via the `numeric`
variation module so the platform computes real rates from real SNMP responses.

    python -m devtools.make_snmprec ../lab/snmpsim/data/mikrotik-lab.snmprec
The file name (minus extension) is the v2c community string.
"""
import sys

RAM, DISK = "1.3.6.1.2.1.25.2.1.2", "1.3.6.1.2.1.25.2.1.4"
IFACES = [
    # idx, name, type, oper, alias, (in_rate, out_rate) bytes/s
    (1, "ether1-wan", 6, 1, "Upstream ISP", (9_000_000, 2_500_000)),
    (2, "ether2", 6, 1, "Core switch", (1_500_000, 7_000_000)),
    (3, "ether3", 6, 2, "", (0, 0)),
    (4, "bridge-lan", 209, 1, "", (1_500_000, 7_000_000)),
]


def hexstr(s: str) -> str:
    return s.encode().hex()


def build():
    r = []
    add = lambda oid, tag, val: r.append((oid, tag, val))  # noqa: E731
    add("1.3.6.1.2.1.1.1.0", "4", "RouterOS CCR2004-16G-2S+")
    add("1.3.6.1.2.1.1.2.0", "6", "1.3.6.1.4.1.14988.1")
    add("1.3.6.1.2.1.1.3.0", "67:numeric", "rate=100,initial=25920000")
    add("1.3.6.1.2.1.1.4.0", "4", "noc@example.net")
    add("1.3.6.1.2.1.1.5.0", "4", "lab-snmp-ccr")
    add("1.3.6.1.2.1.1.6.0", "4", "Lab rack 1")
    add("1.3.6.1.2.1.1.7.0", "2", "78")
    add("1.3.6.1.2.1.2.1.0", "2", str(len(IFACES)))
    for idx, name, iftype, oper, alias, (rin, rout) in IFACES:
        b = f"1.3.6.1.2.1.2.2.1"
        mac = f"4c5e0c1122{idx:02x}"
        add(f"{b}.1.{idx}", "2", str(idx))
        add(f"{b}.2.{idx}", "4", name)
        add(f"{b}.3.{idx}", "2", str(iftype))
        add(f"{b}.4.{idx}", "2", "1500")
        add(f"{b}.5.{idx}", "66", "1000000000")
        add(f"{b}.6.{idx}", "4x", mac)
        add(f"{b}.7.{idx}", "2", "1")
        add(f"{b}.8.{idx}", "2", str(oper))
        add(f"{b}.9.{idx}", "67", "0")
        add(f"{b}.10.{idx}", "65:numeric", f"rate={rin},wrap=1" if rin else "rate=0")
        add(f"{b}.13.{idx}", "65", "0")
        add(f"{b}.14.{idx}", "65:numeric", "rate=0.01" if idx == 1 else "rate=0")
        add(f"{b}.16.{idx}", "65:numeric", f"rate={rout},wrap=1" if rout else "rate=0")
        add(f"{b}.19.{idx}", "65", "0")
        add(f"{b}.20.{idx}", "65", "0")
        x = "1.3.6.1.2.1.31.1.1.1"
        add(f"{x}.1.{idx}", "4", name)
        add(f"{x}.6.{idx}", "70:numeric", f"rate={rin}" if rin else "rate=0")
        add(f"{x}.10.{idx}", "70:numeric", f"rate={rout}" if rout else "rate=0")
        add(f"{x}.15.{idx}", "66", "1000")
        add(f"{x}.18.{idx}", "4", alias)
    add("1.3.6.1.2.1.25.1.1.0", "67:numeric", "rate=100,initial=25920000")
    s = "1.3.6.1.2.1.25.2.3.1"
    for idx, stype, descr, units, size, used in ((65536, RAM, "main memory", 1024, 1048576, 380000), (131072, DISK, "system disk", 1024, 131072, 36000)):
        add(f"{s}.1.{idx}", "2", str(idx))
        add(f"{s}.2.{idx}", "6", stype)
        add(f"{s}.3.{idx}", "4", descr)
        add(f"{s}.4.{idx}", "2", str(units))
        add(f"{s}.5.{idx}", "2", str(size))
        add(f"{s}.6.{idx}", "2", str(used))
    # Fixed per-core load: snmpsim's numeric functions return floats, which some pyasn1/Python
    # combinations refuse to encode as INTEGER (the agent then silently drops the response).
    for cpu, load in zip(range(1, 5), (14, 31, 22, 9)):
        add(f"1.3.6.1.2.1.25.3.3.1.2.{cpu}", "2", str(load))
    # LLDP: local port 2 (ether2) sees the RouterOS lab device (lldpRemTable index timeMark.localPort.remIndex)
    add("1.0.8802.1.1.2.1.3.7.1.3.2", "4", "ether2")
    add("1.0.8802.1.1.2.1.3.7.1.4.2", "4", "ether2")
    add("1.0.8802.1.1.2.1.4.1.1.4.0.2.1", "2", "4")
    add("1.0.8802.1.1.2.1.4.1.1.5.0.2.1", "4x", "4c5e0c99aa01")
    add("1.0.8802.1.1.2.1.4.1.1.6.0.2.1", "2", "5")
    add("1.0.8802.1.1.2.1.4.1.1.7.0.2.1", "4", "ether2")
    add("1.0.8802.1.1.2.1.4.1.1.8.0.2.1", "4", "ether2")
    add("1.0.8802.1.1.2.1.4.1.1.9.0.2.1", "4", "lab-ccr-api")
    add("1.0.8802.1.1.2.1.4.1.1.10.0.2.1", "4", "MikroTik RouterOS 7.16.2")
    add("1.0.8802.1.1.2.1.4.2.1.3.0.2.1.1.4.172.31.250.11", "2", "2")
    # ARP (ipNetToMediaPhysAddress, index ifIndex.ip)
    for host in (20, 21, 22):
        add(f"1.3.6.1.2.1.4.22.1.2.4.192.168.1.{host}", "4x", f"02aabbcc00{host:02x}")
    add("1.3.6.1.4.1.14988.1.1.3.10.0", "2", "440")
    add("1.3.6.1.4.1.14988.1.1.3.11.0", "2", "530")
    add("1.3.6.1.4.1.14988.1.1.4.4.0", "4", "7.16.2")
    add("1.3.6.1.4.1.14988.1.1.7.3.0", "4", "HE10SNMP001")
    r.sort(key=lambda row: tuple(int(p) for p in row[0].split(".")))
    return "\n".join(f"{oid}|{tag}|{val}" for oid, tag, val in r) + "\n"


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "mikrotik-lab.snmprec"
    with open(out, "w") as f:
        f.write(build())
    print(f"wrote {out}")
