"""Notification channel delivery. Each sender raises DeliveryError on failure."""
import hashlib
import hmac
import json
import re
import time

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.core import outbound
from apps.organizations.models import ROLE_RANK, Membership

from .models import NotificationChannel, UserNotification

TELEGRAM_API = "https://api.telegram.org"
AFRICASTALKING_API = "https://api.africastalking.com/version1/messaging"
AFRICASTALKING_SANDBOX = "https://api.sandbox.africastalking.com/version1/messaging"
TWILIO_API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class DeliveryError(Exception):
    pass


def validate(kind, config, secret):
    """Returns cleaned (config, secret) or raises ValueError(dict)."""
    errors = {}
    config, secret = dict(config or {}), dict(secret or {})
    if kind == "email":
        recips = [r.strip() for r in config.get("recipients", []) if r.strip()]
        if not recips or not all(EMAIL_RE.match(r) for r in recips):
            errors["recipients"] = "One or more valid email addresses"
        config = {"recipients": recips[:50]}
        secret = {}
    elif kind == "telegram":
        if not re.match(r"^-?\d+$|^@\w+$", str(config.get("chat_id", ""))):
            errors["chat_id"] = "Numeric chat id or @channel"
        if not re.match(r"^\d+:[\w-]{30,}$", secret.get("bot_token", "")):
            errors["bot_token"] = "Telegram bot token (123456:ABC…)"
        config = {"chat_id": str(config.get("chat_id", ""))}
        secret = {"bot_token": secret.get("bot_token", "")}
    elif kind == "webhook":
        try:
            outbound.validate_url(config.get("url", ""))
        except outbound.OutboundError as exc:
            errors["url"] = str(exc)
        config = {"url": config.get("url", "")}
        secret = {"signing_secret": secret.get("signing_secret", "")} if secret.get("signing_secret") else {}
    elif kind == "sms":
        provider = config.get("provider")
        numbers = [n.strip() for n in config.get("numbers", []) if n.strip()]
        if not numbers or not all(PHONE_RE.match(n) for n in numbers):
            errors["numbers"] = "E.164 phone numbers, e.g. +254712345678"
        if provider == "africastalking":
            if not config.get("username"):
                errors["username"] = "Africa's Talking username"
            if not secret.get("api_key"):
                errors["api_key"] = "Africa's Talking API key"
        elif provider == "twilio":
            if not config.get("account_sid") or not secret.get("auth_token") or not config.get("from_number"):
                errors["twilio"] = "account_sid, from_number and auth_token are required"
        elif provider == "generic":
            try:
                outbound.validate_url(config.get("url", ""))
            except outbound.OutboundError as exc:
                errors["url"] = str(exc)
        else:
            errors["provider"] = "One of africastalking, twilio, generic"
        keep = ("provider", "numbers", "username", "sender_id", "account_sid", "from_number", "url", "sandbox")
        config = {k: v for k, v in {**config, "numbers": numbers}.items() if k in keep}
        secret = {k: secret[k] for k in ("api_key", "auth_token", "token") if secret.get(k)}
    elif kind == "in_app":
        role = config.get("min_role", "operator")
        if role not in ROLE_RANK:
            errors["min_role"] = "viewer, operator, admin or owner"
        config, secret = {"min_role": role}, {}
    else:
        errors["kind"] = "Unsupported channel"
    if errors:
        raise ValueError(errors)
    return config, secret


def render(incident, reason):
    sev = incident.severity.upper()
    prefix = {"resolved": "RESOLVED", "escalation": f"ESCALATED {sev}", "repeat": f"STILL OPEN {sev}", "test": "TEST"}.get(reason, sev)
    subject = f"[{prefix}] {incident.title}"[:250]
    link = f"{getattr(settings, 'PUBLIC_BASE_URL', '').rstrip('/')}/incidents/{incident.pk}" if incident.pk else ""
    lines = [subject, "", incident.detail or "", "",
             f"Device: {incident.device.name} ({incident.device.management_ip})" if incident.device_id else "",
             f"First seen: {incident.first_seen:%Y-%m-%d %H:%M UTC}", f"Occurrences: {incident.occurrences}", link]
    return subject, "\n".join(l for l in lines if l is not None).strip()


def payload(incident, reason):
    return {
        "reason": reason, "id": incident.pk, "status": incident.status, "severity": incident.severity, "title": incident.title,
        "detail": incident.detail, "first_seen": incident.first_seen, "last_seen": incident.last_seen, "occurrences": incident.occurrences,
        "device": {"id": str(incident.device_id), "name": incident.device.name, "ip": incident.device.management_ip} if incident.device_id else None,
        "organization": str(incident.organization_id),
    }


def _ok(status, text):
    if not 200 <= status < 300:
        raise DeliveryError(f"HTTP {status}: {text[:150]}")


def send(channel: NotificationChannel, incident, reason):
    subject, body = render(incident, reason)
    try:
        if channel.kind == "email":
            send_mail(subject, body, None, channel.config["recipients"], fail_silently=False)
        elif channel.kind == "telegram":
            status, text = outbound.post(f"{TELEGRAM_API}/bot{channel.secret['bot_token']}/sendMessage",
                                         json={"chat_id": channel.config["chat_id"], "text": body[:4000], "disable_web_page_preview": True})
            _ok(status, text)
        elif channel.kind == "webhook":
            raw = json.dumps(payload(incident, reason), default=str).encode()
            ts = str(int(time.time()))
            headers = {"Content-Type": "application/json", "X-DEN-Timestamp": ts, "X-DEN-Event": f"incident.{reason}"}
            if channel.secret.get("signing_secret"):
                sig = hmac.new(channel.secret["signing_secret"].encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
                headers["X-DEN-Signature"] = f"sha256={sig}"
            status, text = outbound.post(channel.config["url"], body=raw, headers=headers)
            _ok(status, text)
        elif channel.kind == "sms":
            _sms(channel, subject[:300])
        elif channel.kind == "in_app":
            _in_app(channel, incident, subject)
    except outbound.OutboundError as exc:
        raise DeliveryError(str(exc)) from exc
    except (OSError, KeyError) as exc:
        raise DeliveryError(f"{exc.__class__.__name__}: {exc}"[:200]) from exc


def _sms(channel, text):
    cfg, sec = channel.config, channel.secret
    numbers = cfg["numbers"]
    if cfg["provider"] == "africastalking":
        form = {"username": cfg["username"], "to": ",".join(numbers), "message": text}
        if cfg.get("sender_id"):
            form["from"] = cfg["sender_id"]
        url = AFRICASTALKING_SANDBOX if cfg.get("sandbox") else AFRICASTALKING_API
        status, body = outbound.post(url, form=form, headers={"apiKey": sec["api_key"], "Accept": "application/json"})
        _ok(status, body)
    elif cfg["provider"] == "twilio":
        for n in numbers:
            status, body = outbound.post(TWILIO_API.format(sid=cfg["account_sid"]), form={"To": n, "From": cfg["from_number"], "Body": text},
                                         auth=(cfg["account_sid"], sec["auth_token"]))
            _ok(status, body)
    else:
        headers = {"Authorization": f"Bearer {sec['token']}"} if sec.get("token") else {}
        status, body = outbound.post(cfg["url"], json={"to": numbers, "message": text}, headers=headers)
        _ok(status, body)


def _in_app(channel, incident, subject):
    from apps.monitoring.realtime import broadcast

    min_rank = ROLE_RANK[channel.config.get("min_role", "operator")]
    users = [m.user_id for m in Membership.objects.filter(organization_id=channel.organization_id) if ROLE_RANK[m.role] >= min_rank]
    UserNotification.objects.bulk_create([
        UserNotification(organization_id=channel.organization_id, user_id=u, incident=incident if incident.pk else None,
                         title=subject, severity=incident.severity)
        for u in users
    ])
    broadcast(channel.organization_id, "notification", {"title": subject, "severity": incident.severity, "incident": incident.pk})
