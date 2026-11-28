"""Validation of credential profile options/secrets per kind.

Returns normalised (options, secret). Secrets are only ever written, never read back by the API.
"""
import re

from rest_framework.exceptions import ValidationError

SNMP_AUTH = ["MD5", "SHA", "SHA224", "SHA256", "SHA384", "SHA512"]
SNMP_PRIV = ["DES", "3DES", "AES", "AES192", "AES256"]
SNMP_LEVELS = ["noAuthNoPriv", "authNoPriv", "authPriv"]
ROS_TRANSPORT = ["tls", "plain"]
ROS_TLS_VERIFY = ["fingerprint", "ca", "none"]
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")


def _port(value, default):
    try:
        port = int(value if value not in (None, "") else default)
    except (TypeError, ValueError):
        raise ValidationError({"options": {"port": "Must be an integer"}})
    if not 1 <= port <= 65535:
        raise ValidationError({"options": {"port": "Out of range"}})
    return port


def merge_secret(existing: dict, incoming: dict) -> dict:
    """Empty string / missing = keep existing value; explicit null = remove."""
    merged = dict(existing or {})
    for key, value in (incoming or {}).items():
        if value is None:
            merged.pop(key, None)
        elif value != "":
            merged[key] = value
    return merged


def validate(kind: str, options: dict, secret: dict):
    options = dict(options or {})
    secret = {k: v for k, v in (secret or {}).items() if v not in (None, "")}
    errors = {}

    if kind == "snmp_v2c":
        community = secret.get("community", "")
        if not community:
            errors["community"] = "Community string is required"
        elif community.lower() in {"public", "private"}:
            # allowed (lab/legacy), but surfaced as a weakness in the API
            options["weak_community"] = True
        else:
            options.pop("weak_community", None)
        options = {"port": _port(options.get("port"), 161), **({"weak_community": True} if options.get("weak_community") else {})}
        secret = {"community": community}

    elif kind == "snmp_v3":
        level = options.get("security_level", "authPriv")
        if level not in SNMP_LEVELS:
            errors["security_level"] = f"One of {SNMP_LEVELS}"
        auth_proto = options.get("auth_protocol", "SHA256").upper()
        priv_proto = options.get("priv_protocol", "AES").upper()
        if not secret.get("username"):
            errors["username"] = "Username is required"
        if level in ("authNoPriv", "authPriv"):
            if auth_proto not in SNMP_AUTH:
                errors["auth_protocol"] = f"One of {SNMP_AUTH}"
            if len(secret.get("auth_password", "")) < 8:
                errors["auth_password"] = "SNMPv3 auth passphrase must be at least 8 characters"
        if level == "authPriv":
            if priv_proto not in SNMP_PRIV:
                errors["priv_protocol"] = f"One of {SNMP_PRIV}"
            if len(secret.get("priv_password", "")) < 8:
                errors["priv_password"] = "SNMPv3 privacy passphrase must be at least 8 characters"
        options = {
            "port": _port(options.get("port"), 161),
            "security_level": level,
            "auth_protocol": auth_proto if level != "noAuthNoPriv" else None,
            "priv_protocol": priv_proto if level == "authPriv" else None,
            "context": str(options.get("context", ""))[:64],
        }
        keep = ["username"] + (["auth_password"] if level != "noAuthNoPriv" else []) + (["priv_password"] if level == "authPriv" else [])
        secret = {k: secret[k] for k in keep if k in secret}

    elif kind == "routeros":
        transport = options.get("transport", "tls")
        if transport not in ROS_TRANSPORT:
            errors["transport"] = f"One of {ROS_TRANSPORT}"
        verify = options.get("tls_verify", "fingerprint")
        fingerprint = str(options.get("tls_fingerprint", "")).lower().replace(":", "").strip()
        ca_pem = str(options.get("ca_pem", "")).strip()
        if transport == "tls":
            if verify not in ROS_TLS_VERIFY:
                errors["tls_verify"] = f"One of {ROS_TLS_VERIFY}"
            elif verify == "fingerprint" and not FINGERPRINT_RE.match(fingerprint):
                errors["tls_fingerprint"] = "SHA-256 certificate fingerprint (64 hex chars) is required for tls_verify=fingerprint"
            elif verify == "ca" and "BEGIN CERTIFICATE" not in ca_pem:
                errors["ca_pem"] = "PEM-encoded CA certificate is required for tls_verify=ca"
        if not secret.get("username"):
            errors["username"] = "Username is required"
        if not secret.get("password"):
            errors["password"] = "Password is required"
        default_port = 8729 if transport == "tls" else 8728
        options = {
            "port": _port(options.get("port"), default_port),
            "transport": transport,
            "tls_verify": verify if transport == "tls" else None,
            "tls_fingerprint": fingerprint if transport == "tls" and verify == "fingerprint" else "",
            "ca_pem": ca_pem if transport == "tls" and verify == "ca" else "",
        }
        secret = {"username": secret.get("username", ""), "password": secret.get("password", "")}
    elif kind == "ssh":
        if not secret.get("username"):
            errors["username"] = "Username is required"
        if not secret.get("password") and not secret.get("private_key"):
            errors["password"] = "A password or a private_key (OpenSSH/PEM) is required"
        if secret.get("private_key") and "PRIVATE KEY" not in secret["private_key"]:
            errors["private_key"] = "Expected a PEM/OpenSSH private key"
        pin = str(options.get("host_key_sha256", "")).lower().replace(":", "").strip()
        if pin and not FINGERPRINT_RE.match(pin):
            errors["host_key_sha256"] = "SHA-256 host key fingerprint as 64 hex characters"
        options = {"port": _port(options.get("port"), 22), "host_key_sha256": pin}
        secret = {k: secret[k] for k in ("username", "password", "private_key", "key_passphrase") if secret.get(k)}
    else:
        raise ValidationError({"kind": "Unsupported credential kind"})

    if errors:
        raise ValidationError({"secret_or_options": errors})
    return options, secret


def security_warnings(kind: str, options: dict) -> list:
    warnings = []
    if kind == "snmp_v2c":
        warnings.append("SNMP v2c sends the community string in clear text; prefer SNMP v3 authPriv")
        if options.get("weak_community"):
            warnings.append("Default community string in use")
    if kind == "snmp_v3" and options.get("security_level") != "authPriv":
        warnings.append("SNMP v3 without privacy: traffic is not encrypted")
    if kind == "routeros":
        if options.get("transport") == "plain":
            warnings.append("Plain RouterOS API (8728) sends the password in clear text; use API-SSL (8729)")
        elif options.get("tls_verify") == "none":
            warnings.append("TLS certificate is not verified; vulnerable to man-in-the-middle")
    if kind == "ssh" and not options.get("host_key_sha256"):
        warnings.append("Host key not pinned: trusted on first use, then enforced per device")
    return warnings
