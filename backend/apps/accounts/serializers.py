from django.conf import settings
from django.contrib.auth import password_validation
from django.db import transaction
from rest_framework import serializers

from apps.organizations.models import Membership, Organization, Role

from .models import User


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "mfa_enabled", "date_joined"]
        read_only_fields = fields


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class MfaVerifySerializer(serializers.Serializer):
    mfa_token = serializers.CharField()
    code = serializers.CharField(max_length=10)


class CodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=10)


class PasswordConfirmSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    code = serializers.CharField(max_length=10)


class RegisterSerializer(serializers.Serializer):
    """Self-service sign-up: creates the user and their organisation (as owner)."""

    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    organization_name = serializers.CharField(max_length=120)
    organization_kind = serializers.ChoiceField(choices=Organization.Kind.choices, default=Organization.Kind.OTHER)

    def validate_email(self, value):
        value = value.lower()
        if User.objects.filter(email=value).exists():
            # Generic message: don't confirm which addresses hold accounts.
            raise serializers.ValidationError("Unable to register with this email address")
        return value

    def validate(self, attrs):
        password_validation.validate_password(attrs["password"], User(email=attrs["email"], full_name=attrs.get("full_name", "")))
        return attrs

    @transaction.atomic
    def create(self, validated):
        user = User.objects.create_user(validated["email"], validated["password"], full_name=validated.get("full_name", ""))
        org = Organization.objects.create(
            name=validated["organization_name"],
            kind=validated["organization_kind"],
            max_devices=settings.DEFAULT_ORG_MAX_DEVICES,
        )
        Membership.objects.create(organization=org, user=user, role=Role.OWNER)
        from apps.devices.models import MonitoringProfile

        MonitoringProfile.create_default(org)
        return user
