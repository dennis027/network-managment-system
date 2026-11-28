from apps.core.logging import redact

from .models import AuditLog

SENSITIVE_KEYS = {"password", "secret", "community", "auth_password", "priv_password", "token", "totp_secret"}


def _clean(meta):
    if isinstance(meta, dict):
        return {k: ("***" if k.lower() in SENSITIVE_KEYS else _clean(v)) for k, v in meta.items()}
    if isinstance(meta, list):
        return [_clean(v) for v in meta]
    if isinstance(meta, str):
        return redact(meta)
    return meta


def client_ip(request):
    if request is None:
        return None
    # nginx sets X-Real-IP from the TCP peer; X-Forwarded-For is client-controlled so it is not trusted.
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR")


def record(action, *, request=None, organization=None, actor=None, target=None, metadata=None):
    if actor is None and request is not None and getattr(request, "user", None) and request.user.is_authenticated:
        actor = request.user
    if organization is None and request is not None:
        organization = getattr(request, "organization", None)
    return AuditLog.objects.create(
        organization=organization,
        actor=actor,
        actor_email=getattr(actor, "email", "") or "",
        action=action,
        target_type=target.__class__.__name__ if target is not None else "",
        target_id=str(getattr(target, "pk", "") or ""),
        target_repr=str(target)[:200] if target is not None else "",
        ip_address=client_ip(request),
        user_agent=(request.META.get("HTTP_USER_AGENT", "")[:300] if request is not None else ""),
        metadata=_clean(metadata or {}),
    )
