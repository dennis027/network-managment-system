"""Vendor/model identification from sysObjectID and sysDescr."""
import re

# IANA Private Enterprise Numbers under 1.3.6.1.4.1
ENTERPRISES = {
    "14988": "mikrotik",
    "9": "cisco",
    "41112": "ubiquiti",
    "4413": "ubiquiti",  # EdgeSwitch / Broadcom FASTPATH
    "10002": "ubiquiti",  # Frogfoot (airOS)
    "11863": "tplink",
    "2636": "juniper",
    "8072": "linux",  # net-snmp
    "12356": "fortinet",
    "2011": "huawei",
    "30065": "arista",
}

_ROUTEROS = re.compile(r"RouterOS\s+(?P<model>[\w+\-.]+)", re.I)
_CISCO_VER = re.compile(r"Version\s+(?P<ver>[\w.()]+)", re.I)
_LINUX = re.compile(r"^Linux\s+\S+\s+(?P<ver>\S+)", re.I)


def vendor_from_oid(sys_object_id: str) -> str:
    oid = (sys_object_id or "").lstrip(".")
    prefix = "1.3.6.1.4.1."
    if not oid.startswith(prefix):
        return "unknown"
    pen = oid[len(prefix):].split(".")[0]
    return ENTERPRISES.get(pen, "other")


def identify(sys_object_id: str, sys_descr: str) -> dict:
    vendor = vendor_from_oid(sys_object_id)
    descr = sys_descr or ""
    if vendor == "unknown" and "routeros" in descr.lower():
        vendor = "mikrotik"
    facts = {"vendor": vendor}
    if vendor == "mikrotik":
        m = _ROUTEROS.search(descr)
        if m:
            facts["model"] = m.group("model")
    elif vendor == "cisco":
        m = _CISCO_VER.search(descr)
        if m:
            facts["os_version"] = m.group("ver").rstrip(",")
    elif vendor == "linux":
        m = _LINUX.search(descr)
        if m:
            facts["os_version"] = f"Linux {m.group('ver')}"
    return facts
