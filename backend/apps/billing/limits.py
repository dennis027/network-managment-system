"""Plan limits and feature gates."""
from django.conf import settings
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Plan

FALLBACK = {"max_devices": 25, "max_users": 3, "min_poll_interval": 60, "features": []}


def plan_for(org):
    plan = Plan.objects.filter(code=org.plan).first()
    if plan is None:
        return Plan(code=org.plan, name=org.plan, **FALLBACK)
    return plan


def device_limit(org) -> int:
    """org.max_devices > 0 overrides the plan (custom contracts); 0 = plan limit; plan 0 = unlimited."""
    return org.max_devices or plan_for(org).max_devices


def has_feature(org, feature) -> bool:
    return feature in (plan_for(org).features or [])


def require_feature(org, feature):
    if not has_feature(org, feature):
        from .models import FEATURES

        raise PermissionDenied(f"'{FEATURES.get(feature, feature)}' is not included in your plan ({plan_for(org).name}). Upgrade to enable it.")


def check_device_quota(org, adding=1):
    from apps.devices.models import Device

    limit = device_limit(org)
    if limit and Device.objects.filter(organization=org).count() + adding > limit:
        raise ValidationError(f"Device limit reached for your plan ({limit})")


def check_user_quota(org):
    from apps.organizations.models import Membership

    limit = plan_for(org).max_users
    if limit and Membership.objects.filter(organization=org).count() >= limit:
        raise ValidationError(f"User limit reached for your plan ({limit})")


def check_poll_interval(org, attrs):
    floor = plan_for(org).min_poll_interval
    for key in ("snmp_interval", "routeros_interval"):
        if key in attrs and attrs[key] < floor:
            raise ValidationError({key: f"Your plan allows polling every {floor}s at most"})


def usage(org):
    from apps.devices.models import Device
    from apps.organizations.models import Membership

    plan = plan_for(org)
    return {
        "plan": {"code": plan.code, "name": plan.name, "features": plan.features, "min_poll_interval": plan.min_poll_interval},
        "subscription_status": org.subscription_status,
        "trial_ends_at": org.trial_ends_at,
        "devices": {"used": Device.objects.filter(organization=org).count(), "limit": device_limit(org)},
        "users": {"used": Membership.objects.filter(organization=org).count(), "limit": plan.max_users},
    }
